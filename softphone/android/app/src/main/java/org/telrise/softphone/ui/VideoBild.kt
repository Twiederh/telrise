package org.telrise.softphone.ui

import org.telrise.softphone.L
import android.Manifest
import android.graphics.SurfaceTexture
import android.view.Surface
import android.view.TextureView
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CallEnd
import androidx.compose.material.icons.filled.Cameraswitch
import androidx.compose.material.icons.filled.FullscreenExit
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.Videocam
import androidx.compose.material.icons.filled.VideocamOff
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.delay
import org.telrise.softphone.Kamera
import org.telrise.softphone.SipCore
import org.telrise.softphone.sip.TelriseSipNative

/** Fläche, auf die die C-Schicht zeichnet. Die zuletzt erzeugte Ansicht bekommt das Bild. */
private class BildFlaeche(ctx: android.content.Context, private val fern: Boolean) : TextureView(ctx), TextureView.SurfaceTextureListener {
    private var flaeche: Surface? = null

    init { surfaceTextureListener = this; keepScreenOn = true }

    override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
        flaeche = Surface(st)
        aktiv[if (fern) 1 else 0] = this
        TelriseSipNative.nativeSetVideoSurface(fern, flaeche)
    }
    override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) = Unit
    override fun onSurfaceTextureUpdated(st: SurfaceTexture) = Unit
    override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
        val i = if (fern) 1 else 0
        if (aktiv[i] === this) { aktiv[i] = null; TelriseSipNative.nativeSetVideoSurface(fern, null) }
        flaeche?.release(); flaeche = null
        return true
    }

    companion object { val aktiv = arrayOfNulls<BildFlaeche>(2) }
}

@Composable
private fun Bild(fern: Boolean, modifier: Modifier) = AndroidView(factory = { BildFlaeche(it, fern) }, modifier = modifier)

@Composable
private fun Vorschau(call: SipCore.Call, modifier: Modifier) {
    if (call.sendetVideo) Bild(false, modifier.height(if (tablet()) 160.dp else 112.dp).aspectRatio(SipCore.vorschauVerhaeltnis, matchHeightConstraintsFirst = true)
        .clip(RoundedCornerShape(10.dp)))
}

/** Bild der Gegenstelle mit eigener Vorschau; Tippen öffnet das Vollbild */
@Composable
fun VideoBild(call: SipCore.Call) {
    var voll by remember(call.id) { mutableStateOf(false) }
    if (voll) {
        Vollbild(call) { voll = false }
        return
    }
    Box(Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(Color.Black).clickable { voll = true },
        contentAlignment = Alignment.Center) {
        Bild(true, Modifier.heightIn(max = bildHoehe()).aspectRatio(SipCore.bildVerhaeltnis))
        Vorschau(call, Modifier.align(Alignment.BottomEnd).padding(8.dp))
    }
}

@Composable
private fun Vollbild(call: SipCore.Call, zu: () -> Unit) {
    SipCore.version.intValue
    var knoepfe by remember { mutableStateOf(true) }
    LaunchedEffect(knoepfe) { if (knoepfe) { delay(5000); knoepfe = false } }
    Dialog(onDismissRequest = zu, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black).clickable { knoepfe = !knoepfe }, contentAlignment = Alignment.Center) {
            Bild(true, Modifier.aspectRatio(SipCore.bildVerhaeltnis))
            Box(Modifier.fillMaxSize().safeDrawingPadding().padding(12.dp)) {
                Vorschau(call, Modifier.align(Alignment.TopEnd))
                if (knoepfe) {
                    Text(SipCore.titel(call), Modifier.align(Alignment.TopStart), color = Color.White)
                    Row(Modifier.align(Alignment.BottomCenter), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                        RoundButton(Icons.Filled.MicOff, L("Stumm"), if (call.muted) CallColors.held else CallColors.neutral, 56.dp) {
                            SipCore.mute(call.id, !call.muted)
                        }
                        VideoKnopf(call, 56.dp)
                        if (call.sendetVideo) RoundButton(Icons.Filled.Cameraswitch, L("Kamera"), CallColors.neutral, 56.dp) { SipCore.kameraWechseln() }
                        RoundButton(Icons.Filled.FullscreenExit, L("Verkleinern"), CallColors.neutral, 56.dp, onClick = zu)
                        RoundButton(Icons.Filled.CallEnd, L("Auflegen"), CallColors.hangup, 56.dp) { SipCore.hangup(call.id, 0) }
                    }
                }
            }
        }
    }
}

/** Eigenes Bild ein- und ausschalten; fragt beim ersten Mal nach der Kamera */
@Composable
fun VideoKnopf(call: SipCore.Call, size: androidx.compose.ui.unit.Dp = 64.dp) {
    val ctx = LocalContext.current
    val frage = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ja ->
        if (ja) SipCore.videoSchalten(call.id, true) else SipCore.post(L("Kamera: Berechtigung fehlt"))
    }
    RoundButton(if (call.sendetVideo) Icons.Filled.Videocam else Icons.Filled.VideocamOff,
        if (call.sendetVideo) L("Video aus") else L("Video ein"),
        if (call.sendetVideo) CallColors.active else CallColors.neutral, size) {
        when {
            call.sendetVideo -> SipCore.videoSchalten(call.id, false)
            Kamera.erlaubt(ctx) -> SipCore.videoSchalten(call.id, true)
            else -> frage.launch(Manifest.permission.CAMERA)
        }
    }
}
