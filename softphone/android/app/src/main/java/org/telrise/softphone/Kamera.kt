package org.telrise.softphone

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.ImageFormat
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.display.DisplayManager
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.util.Range
import android.view.Display
import android.view.Surface
import androidx.core.content.ContextCompat
import org.telrise.softphone.sip.TelriseSipNative

/**
 * Kamera für Videogespräche (Camera2). baresip sagt an, wann sie gebraucht wird (onCamera), die Bilder gehen als
 * YUV samt Drehwinkel an die C-Schicht. Alles läuft auf einem eigenen Thread, der baresip-Thread wartet nie.
 */
object Kamera {
    private const val BREITE = 1280
    private const val HOEHE = 720

    private val thread = HandlerThread("telrise-kamera").apply { start() }
    private val h = Handler(thread.looper)
    private lateinit var ctx: Context

    // nur auf dem Kamera-Thread
    private var gewollt = false
    private var vorn = true
    private var geraet: CameraDevice? = null
    private var leser: ImageReader? = null
    private var oeffnet = false

    fun init(c: Context) { ctx = c.applicationContext }

    fun erlaubt(c: Context): Boolean =
        ContextCompat.checkSelfPermission(c, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    /** Aus dem baresip-Thread: öffnen bzw. schließen */
    fun zustand(an: Boolean, dev: String) {
        h.post {
            gewollt = an
            if (an) {
                val v = dev != "back"
                if (geraet != null && v == vorn) return@post
                vorn = v
                schliessen()
                oeffnen()
            } else {
                schliessen()
            }
        }
    }

    /** App wieder im Vordergrund oder Berechtigung erteilt: Android hat die Kamera im Hintergrund weggenommen */
    fun weiter() { h.post { if (gewollt && geraet == null) oeffnen() } }

    private fun schliessen() {
        geraet?.close(); geraet = null
        leser?.close(); leser = null
    }

    @SuppressLint("MissingPermission")
    private fun oeffnen() {
        if (oeffnet || !gewollt) return
        if (!erlaubt(ctx)) { SipCore.post(L("Kamera: Berechtigung fehlt")); return }
        val cm = ctx.getSystemService(CameraManager::class.java)
        try {
            val seite = if (vorn) CameraCharacteristics.LENS_FACING_FRONT else CameraCharacteristics.LENS_FACING_BACK
            val id = cm.cameraIdList.firstOrNull { cm.getCameraCharacteristics(it)[CameraCharacteristics.LENS_FACING] == seite }
                ?: cm.cameraIdList.firstOrNull() ?: run { SipCore.post(L("Keine Kamera vorhanden")); return }
            val ch = cm.getCameraCharacteristics(id)
            val sensor = ch[CameraCharacteristics.SENSOR_ORIENTATION] ?: 0
            val front = ch[CameraCharacteristics.LENS_FACING] == CameraCharacteristics.LENS_FACING_FRONT
            val groessen = ch[CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP]?.getOutputSizes(ImageFormat.YUV_420_888).orEmpty()
            val g = groessen.filter { it.width <= BREITE && it.height <= HOEHE }.maxByOrNull { it.width * it.height }
            val fps = ch[CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES].orEmpty()
                .filter { it.upper == 30 }.maxByOrNull { it.lower }
            oeffnet = true
            cm.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(d: CameraDevice) {
                    oeffnet = false
                    if (!gewollt || front != vorn && cm.cameraIdList.size > 1) { d.close(); if (gewollt) oeffnen(); return }
                    geraet = d
                    starten(d, g?.width ?: BREITE, g?.height ?: HOEHE, sensor, front, fps)
                }
                override fun onDisconnected(d: CameraDevice) {
                    oeffnet = false
                    d.close()
                    if (geraet === d) schliessen()
                }
                override fun onError(d: CameraDevice, fehler: Int) {
                    oeffnet = false
                    d.close()
                    if (geraet === d) schliessen()
                    SipCore.post(L("Kamera: Fehler {0}", fehler))
                }
            }, h)
        } catch (e: Exception) {
            oeffnet = false
            SipCore.post(L("Kamera: {0}", e.message))
        }
    }

    private fun drehung(sensor: Int, front: Boolean): Int {
        val d = ctx.getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY)
        val grad = when (d?.rotation) { Surface.ROTATION_90 -> 90; Surface.ROTATION_180 -> 180; Surface.ROTATION_270 -> 270; else -> 0 }
        return if (front) (sensor + grad) % 360 else (sensor - grad + 360) % 360
    }

    private fun starten(d: CameraDevice, w: Int, ho: Int, sensor: Int, front: Boolean, fps: Range<Int>?) {
        val r = ImageReader.newInstance(w, ho, ImageFormat.YUV_420_888, 3)
        leser = r
        r.setOnImageAvailableListener({ quelle ->
            val b = try { quelle.acquireLatestImage() } catch (e: IllegalStateException) { null } ?: return@setOnImageAvailableListener
            b.use {
                val (y, u, v) = it.planes
                TelriseSipNative.nativeCameraFrame(y.buffer, y.rowStride, u.buffer, v.buffer, u.rowStride, u.pixelStride,
                    it.width, it.height, drehung(sensor, front), System.nanoTime() / 1000)
            }
        }, h)
        try {
            @Suppress("DEPRECATION")
            d.createCaptureSession(listOf(r.surface), object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(s: CameraCaptureSession) {
                    if (geraet !== d) return
                    try {
                        val q = d.createCaptureRequest(CameraDevice.TEMPLATE_RECORD)
                        q.addTarget(r.surface)
                        fps?.let { q[CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE] = it }
                        s.setRepeatingRequest(q.build(), null, h)
                        SipCore.post(L("Kamera {0}, {1}x{2}", if (front) L("vorn") else L("hinten"), w, ho))
                    } catch (e: Exception) {
                        SipCore.post(L("Kamera: {0}", e.message))
                    }
                }
                override fun onConfigureFailed(s: CameraCaptureSession) = SipCore.post(L("Kamera lässt sich nicht einrichten"))
            }, h)
        } catch (e: Exception) {
            SipCore.post(L("Kamera: {0}", e.message))
        }
    }
}
