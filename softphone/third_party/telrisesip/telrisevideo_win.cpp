/*
 * telrisevideo_win.cpp – Video für Telrise Softphone unter Windows (Gegenstück zu telrisevideo.m):
 *
 *   vidsrc  "telrisecam"   Kamera über Media Foundation (IMFSourceReader, NV12); Gerät = symbolischer Link aus
 *                      telrisesip_video_devices (leer = erste Kamera), "test" = Testbild ohne Kamera
 *   vidsrc  "telrisescreen" Bildschirm oder Fenster (GDI), Auswahl über telrisesip_screen_filter ("monitor:<n>",
 *                      "window:<hwnd>"); telrisesip_set_screen schaltet zwischen telrisecam und telrisescreen um
 *   vidisp  "telrisedisp"  Bilder der Gegenstelle -> telrisesip_video_h(remote=true, struct telrisesip_frame *)
 *   vidcodec H264 (packetization-mode=1, Constrained Baseline 42e01f) über die H.264-MFTs von Windows
 *
 *   vidcodec H265          nur, wenn Windows Kodierer und Dekodierer hat („HEVC-Videoerweiterungen“ aus dem Store)
 *
 * RTP-Verpackung/-Entpackung wie telrisevideo.m (FU-A/STAP-A), kodiert und dekodiert wird von Windows.
 *
 * Threads: Die Kamera liest in einem eigenen Thread (ReadSample blockiert) und ruft frameh von dort auf, wie
 * AVFoundation am Mac. Öffnen und Schließen der Kamera laufen ebenfalls dort, nie im baresip-Thread: Das
 * Starten dauert bis zu Sekunden und hielt am Mac das 200 OK auf.
 */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <mferror.h>
#include <mftransform.h>
#include <codecapi.h>
#include <wmcodecdsp.h>
#include <dwmapi.h>
#include <objidl.h>
#include <algorithm>
#include <atomic>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
// gdiplus.h braucht min/max, die NOMINMAX abschaltet
namespace Gdiplus { using std::min; using std::max; }
#include <gdiplus.h>

extern "C" {
#include <re.h>
#include <rem.h>
#include <baresip.h>
#include "telrisesip.h"
#include "telrisecodec.h"
}

#ifdef __MINGW32__
/* Die Kopfdateien von MinGW nennen die Kennung von ICodecAPI nicht */
__CRT_UUID_DECL(ICodecAPI, 0x901db4c7, 0x31ce, 0x41a2, 0x85, 0xdc, 0x8f, 0xa0, 0xbf, 0x41, 0xb8, 0xda)
#endif

#ifndef ENOTSUP
#define ENOTSUP 129
#endif

namespace {

enum { DECODE_MAXSZ = 1048576 };

telrisesip_video_h *video_h;
void *video_arg;

template <class T> void SafeRelease(T *&p)
{
	if (p) {
		p->Release();
		p = nullptr;
	}
}

void emit(bool remote, unsigned w, unsigned h, const uint8_t *y, unsigned ys, const uint8_t *uv, unsigned uvs)
{
	telrisesip_video_h *hd = video_h;
	if (!hd || !y || !uv || !w || !h)
		return;
	struct telrisesip_frame f = { w, h, y, uv, ys, uvs };
	hd(remote, &f, video_arg);
}

std::string Utf8(const wchar_t *w)
{
	if (!w || !*w)
		return "";
	int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
	std::string s(n > 0 ? n - 1 : 0, '\0');
	if (n > 1)
		WideCharToMultiByte(CP_UTF8, 0, w, -1, s.data(), n, nullptr, nullptr);
	return s;
}

std::wstring Wide(const char *s)
{
	if (!s || !*s)
		return L"";
	int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, nullptr, 0);
	std::wstring w(n > 0 ? n - 1 : 0, L'\0');
	if (n > 1)
		MultiByteToWideChar(CP_UTF8, 0, s, -1, w.data(), n);
	return w;
}

/* Kameras (Media Foundation). Aufrufer hat COM und MFStartup. */
struct Camera {
	std::wstring link, name;
};

std::vector<Camera> ListCameras()
{
	std::vector<Camera> out;
	IMFAttributes *attr = nullptr;
	IMFActivate **devs = nullptr;
	UINT32 n = 0;
	if (FAILED(MFCreateAttributes(&attr, 1)))
		return out;
	attr->SetGUID(MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE, MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID);
	if (SUCCEEDED(MFEnumDeviceSources(attr, &devs, &n))) {
		for (UINT32 i = 0; i < n; i++) {
			WCHAR *link = nullptr, *name = nullptr;
			UINT32 len = 0;
			devs[i]->GetAllocatedString(MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_SYMBOLIC_LINK, &link, &len);
			devs[i]->GetAllocatedString(MF_DEVSOURCE_ATTRIBUTE_FRIENDLY_NAME, &name, &len);
			if (link)
				out.push_back({ link, name ? name : L"Kamera" });
			CoTaskMemFree(link);
			CoTaskMemFree(name);
			devs[i]->Release();
		}
		CoTaskMemFree(devs);
	}
	attr->Release();
	return out;
}

/* COM im aktuellen Thread (MTA); Media Foundation läuft prozessweit seit telrisevideo_init */
struct ComScope {
	bool ok;
	ComScope() { ok = SUCCEEDED(CoInitializeEx(nullptr, COINIT_MULTITHREADED)); }
	~ComScope() { if (ok) CoUninitialize(); }
};

/* Kodieren/Dekodieren laufen im Kamera- bzw. baresip-Thread: COM dort einmal je Thread bis zu dessen Ende
 * (nicht im Destruktor freigeben – der läuft womöglich in einem anderen Thread) */
void EnsureCom()
{
	thread_local ComScope com;
	(void)com;
}


/* ---------------------------------------------------------------- Kamera */

/* Gemeinsamer Zustand zwischen baresip (vidsrc_st) und dem Kamera-Thread. Der Thread hält ihn per shared_ptr,
 * baresip gibt seinen vidsrc_st sofort frei: Nach dem Abkoppeln (frameh = NULL unter mx) ruft der Thread nichts
 * mehr von baresip auf. */
struct CamShared {
	std::mutex mx;
	vidsrc_frame_h *frameh = nullptr;
	void *arg = nullptr;
	std::atomic<bool> stop{ false };
	std::wstring dev;
	unsigned want_w = 1280, want_h = 720;
	double want_fps = 30;
};

}  // namespace

struct vidsrc_st {
	std::shared_ptr<CamShared> sh;
};

namespace {

void deliver(CamShared &sh, unsigned w, unsigned h, const uint8_t *y, unsigned ys, const uint8_t *uv, unsigned uvs,
	     uint64_t ts)
{
	emit(false, w, h, y, ys, uv, uvs);
	struct vidframe f;
	memset(&f, 0, sizeof(f));
	f.fmt = VID_FMT_NV12;
	f.size.w = w;
	f.size.h = h;
	f.data[0] = (uint8_t *)y;
	f.linesize[0] = (uint16_t)ys;
	f.data[1] = (uint8_t *)uv;
	f.linesize[1] = (uint16_t)uvs;
	std::lock_guard<std::mutex> l(sh.mx);
	if (sh.frameh && !sh.stop)
		sh.frameh(&f, ts, sh.arg);
}

/* Testbild (Gerät "test"): wandernde Balken, 640x480, 15 Bilder/s */
void test_loop(std::shared_ptr<CamShared> sh)
{
	const unsigned w = 640, h = 480;
	std::vector<uint8_t> buf(w * h * 3 / 2);
	info("telrisevideo: Testbild %ux%u\n", w, h);
	for (unsigned n = 0; !sh->stop; n++) {
		for (unsigned r = 0; r < h; r++)
			for (unsigned c = 0; c < w; c++)
				buf[r * w + c] = (uint8_t)(((c + n * 8) / 40 % 2) ? 200 : 40);
		memset(buf.data() + w * h, 128, w * h / 2);
		deliver(*sh, w, h, buf.data(), w, buf.data() + w * h, w, (uint64_t)n * VIDEO_TIMEBASE / 15);
		Sleep(66);
	}
}

/* Passendes Format der Kamera: möglichst nah an want_w x want_h, mindestens 15 Bilder/s */
HRESULT pick_format(IMFSourceReader *rd, const CamShared &sh, UINT32 *w, UINT32 *h, UINT32 *fn, UINT32 *fd)
{
	long best = -1;
	*w = *h = 0;
	*fn = 30;
	*fd = 1;
	for (DWORD i = 0;; i++) {
		IMFMediaType *t = nullptr;
		if (FAILED(rd->GetNativeMediaType((DWORD)MF_SOURCE_READER_FIRST_VIDEO_STREAM, i, &t)))
			break;
		UINT32 tw = 0, th = 0, n = 0, d = 1;
		MFGetAttributeSize(t, MF_MT_FRAME_SIZE, &tw, &th);
		MFGetAttributeRatio(t, MF_MT_FRAME_RATE, &n, &d);
		t->Release();
		if (!tw || !th || !d)
			continue;
		double fps = (double)n / d;
		if (fps < 14.5)
			continue;
		/* Abstand in Pixeln, größer als gewünscht zählt doppelt */
		long dist = labs((long)tw * th - (long)sh.want_w * sh.want_h);
		if (tw * th > sh.want_w * sh.want_h)
			dist *= 2;
		if (fps > sh.want_fps + 1)
			dist += 1000;   /* 60 Bilder/s nur, wenn nichts anderes da ist */
		if (best < 0 || dist < best) {
			best = dist;
			*w = tw;
			*h = th;
			*fn = n;
			*fd = d;
		}
	}
	return best < 0 ? E_FAIL : S_OK;
}

/* Immer nur ein Kamera-Thread am Gerät: Öffnet baresip die Kamera neu (re-INVITE), während der alte Thread sie
 * noch schließt, wartet der neue (am Mac hält eine gemeinsame Queue die Reihenfolge). */
std::mutex g_cam_device;

void cam_loop(std::shared_ptr<CamShared> sh)
{
	std::lock_guard<std::mutex> device(g_cam_device);
	if (sh->stop)
		return;
	ComScope com;
	IMFAttributes *attr = nullptr;
	IMFMediaSource *src = nullptr;
	IMFSourceReader *rd = nullptr;
	IMFMediaType *out = nullptr;
	HRESULT hr;
	UINT32 w = 0, h = 0, fn = 30, fd = 1;
	unsigned frames = 0;
	std::vector<uint8_t> tmp;

	/* Gerät suchen und öffnen */
	std::vector<Camera> cams = ListCameras();
	const Camera *cam = nullptr;
	for (auto &c : cams)
		if (!sh->dev.empty() && c.link == sh->dev)
			cam = &c;
	if (!cam && !cams.empty())
		cam = &cams.front();
	if (!cam) {
		warning("telrisevideo: keine Kamera gefunden\n");
		return;
	}
	hr = MFCreateAttributes(&attr, 2);
	if (SUCCEEDED(hr))
		hr = attr->SetGUID(MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE, MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID);
	if (SUCCEEDED(hr))
		hr = attr->SetString(MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_SYMBOLIC_LINK, cam->link.c_str());
	if (SUCCEEDED(hr))
		hr = MFCreateDeviceSource(attr, &src);
	SafeRelease(attr);
	if (FAILED(hr)) {
		warning("telrisevideo: Kamera %s öffnen: 0x%08x\n", Utf8(cam->name.c_str()).c_str(), (unsigned)hr);
		goto out;
	}
	/* Der Leser wandelt MJPG/YUY2 der Kamera selbst nach NV12 */
	hr = MFCreateAttributes(&attr, 2);
	if (SUCCEEDED(hr))
		attr->SetUINT32(MF_SOURCE_READER_ENABLE_ADVANCED_VIDEO_PROCESSING, TRUE);
	if (SUCCEEDED(hr))
		hr = MFCreateSourceReaderFromMediaSource(src, attr, &rd);
	SafeRelease(attr);
	if (SUCCEEDED(hr))
		hr = pick_format(rd, *sh, &w, &h, &fn, &fd);
	if (SUCCEEDED(hr)) {
		IMFMediaType *nat = nullptr;
		/* Format der Kamera wählen (das mit der gefundenen Größe), dann NV12 als Ausgabe verlangen */
		for (DWORD i = 0; SUCCEEDED(rd->GetNativeMediaType((DWORD)MF_SOURCE_READER_FIRST_VIDEO_STREAM, i, &nat)); i++) {
			UINT32 tw = 0, th = 0, n = 0, d = 1;
			MFGetAttributeSize(nat, MF_MT_FRAME_SIZE, &tw, &th);
			MFGetAttributeRatio(nat, MF_MT_FRAME_RATE, &n, &d);
			bool hit = tw == w && th == h && n == fn && d == fd;
			if (hit)
				rd->SetCurrentMediaType((DWORD)MF_SOURCE_READER_FIRST_VIDEO_STREAM, nullptr, nat);
			SafeRelease(nat);
			if (hit)
				break;
		}
		hr = MFCreateMediaType(&out);
	}
	if (SUCCEEDED(hr)) {
		out->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
		out->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_NV12);
		MFSetAttributeSize(out, MF_MT_FRAME_SIZE, w, h);
		MFSetAttributeRatio(out, MF_MT_FRAME_RATE, fn, fd);
		hr = rd->SetCurrentMediaType((DWORD)MF_SOURCE_READER_FIRST_VIDEO_STREAM, nullptr, out);
	}
	if (FAILED(hr)) {
		warning("telrisevideo: Kamera %s: kein NV12 (0x%08x)\n", Utf8(cam->name.c_str()).c_str(), (unsigned)hr);
		goto out;
	}
	info("telrisevideo: Kamera %s, %ux%u, %.0f Bilder/s\n", Utf8(cam->name.c_str()).c_str(), w, h,
	     fd ? (double)fn / fd : 0.0);

	while (!sh->stop) {
		DWORD stream = 0, flags = 0;
		LONGLONG t = 0;
		IMFSample *s = nullptr;
		hr = rd->ReadSample((DWORD)MF_SOURCE_READER_FIRST_VIDEO_STREAM, 0, &stream, &flags, &t, &s);
		if (FAILED(hr) || (flags & (MF_SOURCE_READERF_ERROR | MF_SOURCE_READERF_ENDOFSTREAM))) {
			warning("telrisevideo: Kamera beendet (0x%08x, Flags %lu)\n", (unsigned)hr, (unsigned long)flags);
			SafeRelease(s);
			break;
		}
		if (!s)
			continue;
		IMFMediaBuffer *mb = nullptr;
		if (SUCCEEDED(s->ConvertToContiguousBuffer(&mb))) {
			IMF2DBuffer *b2 = nullptr;
			BYTE *p = nullptr;
			LONG pitch = 0;
			DWORD len = 0;
			bool locked2d = SUCCEEDED(mb->QueryInterface(IID_PPV_ARGS(&b2))) && SUCCEEDED(b2->Lock2D(&p, &pitch));
			if (!locked2d) {
				SafeRelease(b2);
				if (SUCCEEDED(mb->Lock(&p, nullptr, &len)))
					pitch = (LONG)w;
				else
					p = nullptr;
			}
			if (p && pitch > 0) {
				if (frames++ == 0)
					info("telrisevideo: Kamera liefert Bilder %ux%u\n", w, h);
				deliver(*sh, w, h, p, (unsigned)pitch, p + (size_t)pitch * h, (unsigned)pitch,
					(uint64_t)(t / 10));   /* 100 ns -> µs (VIDEO_TIMEBASE) */
			}
			if (p) {
				if (locked2d)
					b2->Unlock2D();
				else
					mb->Unlock();
			}
			SafeRelease(b2);
			mb->Release();
		}
		s->Release();
	}

 out:
	SafeRelease(out);
	SafeRelease(rd);
	if (src) {
		src->Shutdown();
		src->Release();
	}
}

void cam_destructor(void *arg)
{
	struct vidsrc_st *st = (struct vidsrc_st *)arg;
	if (st->sh) {
		/* Abkoppeln: wartet höchstens, bis ein gerade laufender frameh fertig ist. Das Schließen der Kamera
		 * erledigt der Thread selbst (dauert, baresip schickte sonst das BYE erst danach). */
		std::lock_guard<std::mutex> l(st->sh->mx);
		st->sh->stop = true;
		st->sh->frameh = nullptr;
	}
	st->~vidsrc_st();
}

int cam_alloc(struct vidsrc_st **stp, const struct vidsrc *vs, struct vidsrc_prm *prm, const struct vidsz *size,
	      const char *fmt, const char *dev, vidsrc_frame_h *frameh, vidsrc_packet_h *packeth,
	      vidsrc_error_h *errorh, void *arg)
{
	(void)vs; (void)fmt; (void)packeth; (void)errorh;
	if (!stp || !frameh)
		return EINVAL;
	void *mem = mem_zalloc(sizeof(struct vidsrc_st), cam_destructor);
	if (!mem)
		return ENOMEM;
	struct vidsrc_st *st = new (mem) vidsrc_st();
	st->sh = std::make_shared<CamShared>();
	st->sh->frameh = frameh;
	st->sh->arg = arg;
	st->sh->dev = Wide(dev);
	if (size && size->w && size->h) {
		st->sh->want_w = size->w;
		st->sh->want_h = size->h;
	}
	if (prm && prm->fps > 0)
		st->sh->want_fps = prm->fps;
	try {
		std::shared_ptr<CamShared> sh = st->sh;
		bool test = dev && 0 == str_casecmp(dev, "test");
		std::thread([sh, test] { if (test) test_loop(sh); else cam_loop(sh); }).detach();
	}
	catch (...) {
		mem_deref(st);
		return ENOMEM;
	}
	*stp = st;
	return 0;
}


/* ---------------------------------------------------------------- Bildschirm */

/* vidsrc "telrisescreen": Bildschirm oder Fenster über GDI (BitBlt bzw. PrintWindow), 10 Bilder/s, verkleinert auf
 * höchstens 1920x1080 und nach NV12 gewandelt. Auswahl (telrisesip_screen_filter/_update) als Text:
 *   "monitor:<n>"   n-ter Bildschirm (EnumDisplayMonitors), leer = Hauptbildschirm
 *   "window:<hwnd>" Fenster (Handle dezimal); minimiert bleibt das letzte Bild stehen */
std::mutex g_screen_mx;
std::string g_screen_spec;
std::atomic<int> g_screen_running{ 0 };
std::vector<float> g_marks;   /* unter g_screen_mx, siehe telrisesip_screen_marks */

/* Markierungen ins verkleinerte Bild zeichnen; mouse = Mauszeiger darin (NULL = nicht im geteilten Bereich) */
void draw_marks(HDC dc, unsigned w, unsigned h, const std::vector<float> &m, const POINT *mouse)
{
	using namespace Gdiplus;
	static ULONG_PTR token = 0;
	if (!token) {
		GdiplusStartupInput in;
		if (GdiplusStartup(&token, &in, nullptr) != Ok)
			return;
	}
	Graphics g(dc);
	g.SetSmoothingMode(SmoothingModeAntiAlias);
	std::vector<PointF> pts;
	for (size_t i = 0; i + 7 <= m.size();) {
		const float *p = &m[i];
		size_t n = p[6] > 0 ? (size_t)p[6] : 0;
		if (!n || i + 7 + 2 * n > m.size())
			break;
		Color col((BYTE)(p[4] * 255), (BYTE)(p[1] * 255), (BYTE)(p[2] * 255), (BYTE)(p[3] * 255));
		REAL width = p[5] * w;
		if (p[0] > 0) {
			if (mouse) {
				SolidBrush br(col);
				g.FillEllipse(&br, (REAL)mouse->x - width, (REAL)mouse->y - width, 2 * width, 2 * width);
			}
		} else {
			pts.clear();
			for (size_t k = 0; k < n; k++)
				pts.push_back(PointF(p[7 + 2 * k] * w, p[8 + 2 * k] * h));
			if (n == 1)
				pts.push_back(PointF(pts[0].X + 0.1f, pts[0].Y));
			Pen pen(col, std::max(1.5f, width));
			pen.SetStartCap(LineCapRound);
			pen.SetEndCap(LineCapRound);
			pen.SetLineJoin(LineJoinRound);
			g.DrawLines(&pen, pts.data(), (INT)pts.size());
		}
		i += 7 + 2 * n;
	}
}

struct MonitorList {
	std::vector<RECT> rects;
	static BOOL CALLBACK add(HMONITOR m, HDC, LPRECT, LPARAM p)
	{
		MONITORINFO mi = { sizeof(mi) };
		if (GetMonitorInfoW(m, &mi)) {
			auto *l = (MonitorList *)p;
			if (mi.dwFlags & MONITORINFOF_PRIMARY)
				l->rects.insert(l->rects.begin(), mi.rcMonitor);
			else
				l->rects.push_back(mi.rcMonitor);
		}
		return TRUE;
	}
};

/* Zielgröße: Seitenverhältnis behalten, höchstens 1920x1080, gerade Kantenlängen */
void fit_size(int sw, int sh, unsigned *w, unsigned *h)
{
	double f = 1.0;
	if (sw > 1920) f = std::min(f, 1920.0 / sw);
	if (sh > 1080) f = std::min(f, 1080.0 / sh);
	*w = std::max(16u, (unsigned)(sw * f) & ~1u);
	*h = std::max(16u, (unsigned)(sh * f) & ~1u);
}

/* BGRA (oben nach unten) -> NV12, BT.601 begrenzter Bereich */
void bgra_to_nv12(const uint8_t *src, unsigned w, unsigned h, uint8_t *y, uint8_t *uv)
{
	for (unsigned r = 0; r < h; r++) {
		const uint8_t *s = src + (size_t)r * w * 4;
		uint8_t *d = y + (size_t)r * w;
		for (unsigned c = 0; c < w; c++, s += 4)
			d[c] = (uint8_t)(((66 * s[2] + 129 * s[1] + 25 * s[0] + 128) >> 8) + 16);
	}
	for (unsigned r = 0; r < h / 2; r++) {
		const uint8_t *s0 = src + (size_t)(2 * r) * w * 4, *s1 = s0 + (size_t)w * 4;
		uint8_t *d = uv + (size_t)r * w;
		for (unsigned c = 0; c < w / 2; c++) {
			int b = s0[8 * c] + s0[8 * c + 4] + s1[8 * c] + s1[8 * c + 4];
			int g = s0[8 * c + 1] + s0[8 * c + 5] + s1[8 * c + 1] + s1[8 * c + 5];
			int rr = s0[8 * c + 2] + s0[8 * c + 6] + s1[8 * c + 2] + s1[8 * c + 6];
			b >>= 2; g >>= 2; rr >>= 2;
			d[2 * c] = (uint8_t)(((-38 * rr - 74 * g + 112 * b + 128) >> 8) + 128);
			d[2 * c + 1] = (uint8_t)(((112 * rr - 94 * g - 18 * b + 128) >> 8) + 128);
		}
	}
}

void screen_loop(std::shared_ptr<CamShared> sh)
{
	g_screen_running++;
	HDC screen = GetDC(nullptr);
	HDC mem = CreateCompatibleDC(screen), src = CreateCompatibleDC(screen);
	HBITMAP dib = nullptr, srcbmp = nullptr;
	uint8_t *bits = nullptr;
	unsigned w = 0, h = 0;
	int srcw = 0, srch = 0;
	std::vector<uint8_t> nv12;
	std::string spec;
	std::vector<float> marks;
	uint64_t t0 = GetTickCount64();
	SetStretchBltMode(mem, HALFTONE);
	SetBrushOrgEx(mem, 0, 0, nullptr);
	info("telrisevideo: Bildschirm teilen gestartet\n");

	while (!sh->stop) {
		ULONGLONG tick = GetTickCount64();
		{
			std::lock_guard<std::mutex> l(g_screen_mx);
			spec = g_screen_spec;
			marks = g_marks;
		}
		/* Quelle bestimmen */
		HWND wnd = nullptr;
		RECT area = { 0, 0, 0, 0 };
		if (spec.rfind("window:", 0) == 0) {
			wnd = (HWND)(uintptr_t)_strtoui64(spec.c_str() + 7, nullptr, 10);
			if (!IsWindow(wnd) || IsIconic(wnd)) {
				Sleep(100);
				continue;   /* minimiert/geschlossen: letztes Bild bleibt beim Empfänger stehen */
			}
			if (FAILED(DwmGetWindowAttribute(wnd, DWMWA_EXTENDED_FRAME_BOUNDS, &area, sizeof(area))))
				GetWindowRect(wnd, &area);
		} else {
			MonitorList ml;
			EnumDisplayMonitors(nullptr, nullptr, MonitorList::add, (LPARAM)&ml);
			size_t n = spec.rfind("monitor:", 0) == 0 ? (size_t)atoi(spec.c_str() + 8) : 0;
			if (!ml.rects.empty())
				area = ml.rects[n < ml.rects.size() ? n : 0];
		}
		int aw = area.right - area.left, ah = area.bottom - area.top;
		if (aw < 16 || ah < 16) {
			Sleep(100);
			continue;
		}
		unsigned nw, nh;
		fit_size(aw, ah, &nw, &nh);
		if (nw != w || nh != h || !dib) {
			if (dib) DeleteObject(dib);
			BITMAPINFO bi = {};
			bi.bmiHeader.biSize = sizeof(bi.bmiHeader);
			bi.bmiHeader.biWidth = (LONG)nw;
			bi.bmiHeader.biHeight = -(LONG)nh;   /* oben nach unten */
			bi.bmiHeader.biPlanes = 1;
			bi.bmiHeader.biBitCount = 32;
			bi.bmiHeader.biCompression = BI_RGB;
			dib = CreateDIBSection(screen, &bi, DIB_RGB_COLORS, (void **)&bits, nullptr, 0);
			if (!dib)
				break;
			SelectObject(mem, dib);
			w = nw;
			h = nh;
			nv12.resize((size_t)w * h * 3 / 2);
		}
		if (wnd) {
			/* Fenster auch verdeckt: PrintWindow mit PW_RENDERFULLCONTENT (DirectX-Inhalte) */
			RECT wr;
			GetWindowRect(wnd, &wr);
			int ww = wr.right - wr.left, wh = wr.bottom - wr.top;
			if (!srcbmp || ww != srcw || wh != srch) {
				if (srcbmp) DeleteObject(srcbmp);
				srcbmp = CreateCompatibleBitmap(screen, ww, wh);
				SelectObject(src, srcbmp);
				srcw = ww;
				srch = wh;
			}
			PrintWindow(wnd, src, 2 /* PW_RENDERFULLCONTENT */);
			/* sichtbarer Rahmen (ohne Schatten) innerhalb des Fensterrechtecks */
			StretchBlt(mem, 0, 0, (int)w, (int)h, src, area.left - wr.left, area.top - wr.top, aw, ah, SRCCOPY);
		} else {
			StretchBlt(mem, 0, 0, (int)w, (int)h, screen, area.left, area.top, aw, ah, SRCCOPY | CAPTUREBLT);
		}
		/* Mauszeiger, bei einem Fenster nur, wenn er wirklich darauf steht (beim Markieren liegt die eigene Zeichenfläche
		 * darüber) */
		CURSORINFO ci = { sizeof(ci) };
		bool cursor = GetCursorInfo(&ci) && (ci.flags & CURSOR_SHOWING) && PtInRect(&area, ci.ptScreenPos);
		if (cursor && wnd) {
			HWND hit = WindowFromPoint(ci.ptScreenPos);
			DWORD pid = 0;
			if (hit)
				GetWindowThreadProcessId(hit, &pid);
			cursor = hit && (GetAncestor(hit, GA_ROOTOWNER) == GetAncestor(wnd, GA_ROOTOWNER) || pid == GetCurrentProcessId());
		}
		POINT mp = { 0, 0 };
		if (cursor) {
			mp.x = (LONG)((ci.ptScreenPos.x - area.left) * (double)w / aw);
			mp.y = (LONG)((ci.ptScreenPos.y - area.top) * (double)h / ah);
		}
		if (!marks.empty())
			draw_marks(mem, w, h, marks, cursor ? &mp : nullptr);
		if (cursor) {
			ICONINFO ii;
			if (GetIconInfo(ci.hCursor, &ii)) {
				int cx = (int)((ci.ptScreenPos.x - area.left - (int)ii.xHotspot) * (double)w / aw);
				int cy = (int)((ci.ptScreenPos.y - area.top - (int)ii.yHotspot) * (double)h / ah);
				DrawIconEx(mem, cx, cy, ci.hCursor, 0, 0, 0, nullptr, DI_NORMAL);
				if (ii.hbmMask) DeleteObject(ii.hbmMask);
				if (ii.hbmColor) DeleteObject(ii.hbmColor);
			}
		}
		GdiFlush();
		bgra_to_nv12(bits, w, h, nv12.data(), nv12.data() + (size_t)w * h);
		deliver(*sh, w, h, nv12.data(), w, nv12.data() + (size_t)w * h, w,
			(GetTickCount64() - t0) * (VIDEO_TIMEBASE / 1000));
		ULONGLONG spent = GetTickCount64() - tick;
		if (spent < 100)
			Sleep((DWORD)(100 - spent));
	}

	if (dib) DeleteObject(dib);
	if (srcbmp) DeleteObject(srcbmp);
	DeleteDC(mem);
	DeleteDC(src);
	ReleaseDC(nullptr, screen);
	info("telrisevideo: Bildschirm teilen beendet\n");
	g_screen_running--;
}

int screen_alloc(struct vidsrc_st **stp, const struct vidsrc *vs, struct vidsrc_prm *prm, const struct vidsz *size,
		 const char *fmt, const char *dev, vidsrc_frame_h *frameh, vidsrc_packet_h *packeth,
		 vidsrc_error_h *errorh, void *arg)
{
	(void)vs; (void)prm; (void)size; (void)fmt; (void)dev; (void)packeth; (void)errorh;
	if (!stp || !frameh)
		return EINVAL;
	void *mem = mem_zalloc(sizeof(struct vidsrc_st), cam_destructor);
	if (!mem)
		return ENOMEM;
	struct vidsrc_st *st = new (mem) vidsrc_st();
	st->sh = std::make_shared<CamShared>();
	st->sh->frameh = frameh;
	st->sh->arg = arg;
	try {
		std::shared_ptr<CamShared> sh = st->sh;
		std::thread([sh] { screen_loop(sh); }).detach();
	}
	catch (...) {
		mem_deref(st);
		return ENOMEM;
	}
	*stp = st;
	return 0;
}


/* ---------------------------------------------------------------- Anzeige */

}  // namespace

struct vidisp_st {
	std::vector<uint8_t> nv12;
};

namespace {

void disp_destructor(void *arg)
{
	((struct vidisp_st *)arg)->~vidisp_st();
}

int disp_alloc(struct vidisp_st **vp, const struct vidisp *vd, struct vidisp_prm *prm, const char *dev,
	       vidisp_resize_h *resizeh, void *arg)
{
	(void)vd; (void)prm; (void)dev; (void)resizeh; (void)arg;
	void *mem = mem_zalloc(sizeof(struct vidisp_st), disp_destructor);
	if (!mem)
		return ENOMEM;
	*vp = new (mem) vidisp_st();
	return 0;
}

int disp_disp(struct vidisp_st *st, const char *title, const struct vidframe *f, uint64_t ts)
{
	(void)title; (void)ts;
	if (!f || !f->data[0])
		return 0;
	unsigned w = f->size.w, h = f->size.h;
	if (f->fmt == VID_FMT_NV12) {
		emit(true, w, h, f->data[0], f->linesize[0], f->data[1], f->linesize[1]);
		return 0;
	}
	if (f->fmt != VID_FMT_YUV420P)
		return ENOTSUP;
	/* YUV420P -> NV12 (Anzeige erwartet NV12) */
	st->nv12.resize((size_t)w * h * 3 / 2);
	uint8_t *y = st->nv12.data(), *uv = y + (size_t)w * h;
	for (unsigned r = 0; r < h; r++)
		memcpy(y + (size_t)r * w, f->data[0] + (size_t)r * f->linesize[0], w);
	for (unsigned r = 0; r < h / 2; r++) {
		const uint8_t *u = f->data[1] + (size_t)r * f->linesize[1], *v = f->data[2] + (size_t)r * f->linesize[2];
		uint8_t *d = uv + (size_t)r * w;
		for (unsigned c = 0; c < w / 2; c++) {
			d[2 * c] = u[c];
			d[2 * c + 1] = v[c];
		}
	}
	emit(true, w, h, y, w, uv, w);
	return 0;
}


/* ---------------------------------------------------------------- MFT-Hilfen */

/* Eine Probe mit eigenem Speicher (die H.264-MFTs von Windows stellen ihre Ausgabe nicht selbst bereit) */
IMFSample *new_sample(DWORD size)
{
	IMFSample *s = nullptr;
	IMFMediaBuffer *b = nullptr;
	if (FAILED(MFCreateSample(&s)))
		return nullptr;
	if (FAILED(MFCreateMemoryBuffer(size ? size : 1, &b)) || FAILED(s->AddBuffer(b))) {
		SafeRelease(b);
		s->Release();
		return nullptr;
	}
	b->Release();
	return s;
}

/* Ausgabe holen: true = Bild/Daten in *out (Aufrufer gibt frei), false = braucht mehr Eingabe (oder Fehler in *hrp) */
bool pull_output(IMFTransform *t, IMFSample **out, HRESULT *hrp)
{
	MFT_OUTPUT_STREAM_INFO si = {};
	*out = nullptr;
	*hrp = t->GetOutputStreamInfo(0, &si);
	if (FAILED(*hrp))
		return false;
	bool own = !(si.dwFlags & (MFT_OUTPUT_STREAM_PROVIDES_SAMPLES | MFT_OUTPUT_STREAM_CAN_PROVIDE_SAMPLES));
	MFT_OUTPUT_DATA_BUFFER ob = {};
	if (own) {
		ob.pSample = new_sample(si.cbSize);
		if (!ob.pSample) {
			*hrp = E_OUTOFMEMORY;
			return false;
		}
	}
	DWORD status = 0;
	*hrp = t->ProcessOutput(0, 1, &ob, &status);
	SafeRelease(ob.pEvents);
	if (FAILED(*hrp)) {
		SafeRelease(ob.pSample);
		return false;
	}
	*out = ob.pSample;
	return *out != nullptr;
}


/* ---------------------------------------------------------------- Kodierer */

}  // namespace

struct videnc_state {
	bool h265;
	struct videnc_param prm;
	videnc_packet_h *pkth;
	const struct video *vid;
	IMFTransform *mft;
	ICodecAPI *api;
	struct vidsz size;
	struct mbuf *out;      /* Annex-B des zuletzt kodierten Bildes */
	std::vector<uint8_t> seqhdr;   /* SPS/PPS (Annex-B) aus dem Ausgabeformat */
};

namespace {

void enc_reset(struct videnc_state *st)
{
	if (st->mft) {
		st->mft->ProcessMessage(MFT_MESSAGE_NOTIFY_END_OF_STREAM, 0);
		st->mft->ProcessMessage(MFT_MESSAGE_NOTIFY_END_STREAMING, 0);
	}
	SafeRelease(st->api);
	SafeRelease(st->mft);
	st->size.w = st->size.h = 0;
}

void enc_destructor(void *arg)
{
	struct videnc_state *st = (struct videnc_state *)arg;
	enc_reset(st);
	mem_deref(st->out);
	st->~videnc_state();
}

void set_api_u32(ICodecAPI *api, const GUID &key, ULONG v)
{
	if (!api)
		return;
	VARIANT var;
	VariantInit(&var);
	var.vt = VT_UI4;
	var.ulVal = v;
	api->SetValue(&key, &var);
}

void set_api_bool(ICodecAPI *api, const GUID &key, bool v)
{
	if (!api)
		return;
	VARIANT var;
	VariantInit(&var);
	var.vt = VT_BOOL;
	var.boolVal = v ? VARIANT_TRUE : VARIANT_FALSE;
	api->SetValue(&key, &var);
}

/* H.265 über die Erweiterung aus dem Store: nur synchrone MFTs (asynchrone Hardware-MFTs arbeiten anders) */
HRESULT hevc_mft(bool encoder, IMFTransform **mft)
{
	MFT_REGISTER_TYPE_INFO nv12 = { MFMediaType_Video, MFVideoFormat_NV12 };
	MFT_REGISTER_TYPE_INFO hevc = { MFMediaType_Video, MFVideoFormat_HEVC };
	IMFActivate **a = nullptr;
	UINT32 n = 0;
	*mft = nullptr;
	HRESULT hr = MFTEnumEx(encoder ? MFT_CATEGORY_VIDEO_ENCODER : MFT_CATEGORY_VIDEO_DECODER,
			       MFT_ENUM_FLAG_SYNCMFT | MFT_ENUM_FLAG_SORTANDFILTER,
			       encoder ? &nv12 : &hevc, encoder ? &hevc : nullptr, &a, &n);
	if (FAILED(hr))
		return hr;
	hr = MF_E_TOPO_CODEC_NOT_FOUND;
	for (UINT32 i = 0; i < n; i++) {
		if (!*mft)
			hr = a[i]->ActivateObject(IID_PPV_ARGS(mft));
		a[i]->Release();
	}
	CoTaskMemFree(a);
	return *mft ? S_OK : hr;
}

int enc_open(struct videnc_state *st, unsigned w, unsigned h)
{
	enc_reset(st);
	HRESULT hr = st->h265 ? hevc_mft(true, &st->mft)
		: CoCreateInstance(CLSID_CMSH264EncoderMFT, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&st->mft));
	if (FAILED(hr)) {
		warning("telrisevideo: Kodierer fehlt (0x%08x)\n", (unsigned)hr);
		return ENODEV;
	}
	st->mft->QueryInterface(IID_PPV_ARGS(&st->api));
	unsigned fps = st->prm.fps > 0 ? (unsigned)(st->prm.fps + 0.5) : 30;
	unsigned br = st->prm.bitrate ? st->prm.bitrate : 1500000;

	IMFMediaType *ot = nullptr, *it = nullptr;
	hr = MFCreateMediaType(&ot);
	if (SUCCEEDED(hr)) {
		ot->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
		ot->SetGUID(MF_MT_SUBTYPE, st->h265 ? MFVideoFormat_HEVC : MFVideoFormat_H264);
		ot->SetUINT32(MF_MT_AVG_BITRATE, br);
		MFSetAttributeSize(ot, MF_MT_FRAME_SIZE, w, h);
		MFSetAttributeRatio(ot, MF_MT_FRAME_RATE, fps, 1);
		MFSetAttributeRatio(ot, MF_MT_PIXEL_ASPECT_RATIO, 1, 1);
		ot->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
		/* Baseline ohne B-Bilder: das verstehen die Cisco-Telefone und Webex (42e01f im SDP) */
		ot->SetUINT32(MF_MT_MPEG2_PROFILE, st->h265 ? (UINT32)eAVEncH265VProfile_Main_420_8
			: (UINT32)eAVEncH264VProfile_Base);
		hr = st->mft->SetOutputType(0, ot, 0);
	}
	if (SUCCEEDED(hr))
		hr = MFCreateMediaType(&it);
	if (SUCCEEDED(hr)) {
		it->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
		it->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_NV12);
		MFSetAttributeSize(it, MF_MT_FRAME_SIZE, w, h);
		MFSetAttributeRatio(it, MF_MT_FRAME_RATE, fps, 1);
		MFSetAttributeRatio(it, MF_MT_PIXEL_ASPECT_RATIO, 1, 1);
		it->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
		hr = st->mft->SetInputType(0, it, 0);
	}
	SafeRelease(ot);
	SafeRelease(it);
	if (FAILED(hr)) {
		warning("telrisevideo: Kodierer %ux%u: 0x%08x\n", w, h, (unsigned)hr);
		enc_reset(st);
		return ENODEV;
	}
	/* Geringe Verzögerung: ein Bild rein, ein Bild raus; alle 5 s ein Schlüsselbild wie am Mac */
	set_api_bool(st->api, CODECAPI_AVLowLatencyMode, true);
	set_api_u32(st->api, CODECAPI_AVEncCommonRateControlMode, eAVEncCommonRateControlMode_CBR);
	set_api_u32(st->api, CODECAPI_AVEncCommonMeanBitRate, br);
	set_api_u32(st->api, CODECAPI_AVEncMPVGOPSize, fps * 5);
	set_api_u32(st->api, CODECAPI_AVEncMPVDefaultBPictureCount, 0);

	/* SPS/PPS: stehen im Ausgabeformat (MF_MT_MPEG_SEQUENCE_HEADER, Annex-B) */
	st->seqhdr.clear();
	IMFMediaType *cur = nullptr;
	if (SUCCEEDED(st->mft->GetOutputCurrentType(0, &cur))) {
		UINT32 n = 0;
		if (SUCCEEDED(cur->GetBlobSize(MF_MT_MPEG_SEQUENCE_HEADER, &n)) && n) {
			st->seqhdr.resize(n);
			cur->GetBlob(MF_MT_MPEG_SEQUENCE_HEADER, st->seqhdr.data(), n, nullptr);
		}
		cur->Release();
	}
	st->mft->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
	st->mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);
	st->size.w = w;
	st->size.h = h;
	info("telrisevideo: Kodierer %s %ux%u, %u kbit/s\n", st->h265 ? "H265" : "H264", w, h, br / 1000);
	return 0;
}

int enc_update(struct videnc_state **vesp, const struct vidcodec *vc, struct videnc_param *prm, const char *fmtp,
	       videnc_packet_h *pkth, const struct video *vid)
{
	(void)fmtp;
	if (!vesp || !vc || !prm || !pkth)
		return EINVAL;
	if (*vesp) {
		(*vesp)->prm = *prm;
		return 0;
	}
	void *mem = mem_zalloc(sizeof(struct videnc_state), enc_destructor);
	if (!mem)
		return ENOMEM;
	struct videnc_state *st = new (mem) videnc_state();
	st->h265 = 0 == str_casecmp(vc->name, "H265");
	st->prm = *prm;
	st->pkth = pkth;
	st->vid = vid;
	st->out = mbuf_alloc(65536);
	if (!st->out) {
		mem_deref(st);
		return ENOMEM;
	}
	*vesp = st;
	return 0;
}

int enc_encode(struct videnc_state *st, bool update, const struct vidframe *f, uint64_t ts)
{
	if (!st || !f || (f->fmt != VID_FMT_NV12 && f->fmt != VID_FMT_YUV420P))
		return EINVAL;
	EnsureCom();
	bool first = false;
	unsigned w = f->size.w & ~1u, h = f->size.h & ~1u;
	if (!st->mft || st->size.w != w || st->size.h != h) {
		int err = enc_open(st, w, h);
		if (err)
			return err;
		first = true;
	}
	if (update || first)
		set_api_u32(st->api, CODECAPI_AVEncVideoForceKeyFrame, 1);

	DWORD size = w * h * 3 / 2;
	IMFSample *in = new_sample(size);
	if (!in)
		return ENOMEM;
	IMFMediaBuffer *b = nullptr;
	BYTE *p = nullptr;
	in->GetBufferByIndex(0, &b);
	if (!b || FAILED(b->Lock(&p, nullptr, nullptr))) {
		SafeRelease(b);
		in->Release();
		return ENOMEM;
	}
	for (unsigned r = 0; r < h; r++)
		memcpy(p + (size_t)r * w, f->data[0] + (size_t)r * f->linesize[0], w);
	uint8_t *uv = p + (size_t)w * h;
	for (unsigned r = 0; r < h / 2; r++) {
		uint8_t *d = uv + (size_t)r * w;
		if (f->fmt == VID_FMT_NV12) {
			memcpy(d, f->data[1] + (size_t)r * f->linesize[1], w);
		}
		else {
			const uint8_t *u = f->data[1] + (size_t)r * f->linesize[1], *v = f->data[2] + (size_t)r * f->linesize[2];
			for (unsigned c = 0; c < w / 2; c++) {
				d[2 * c] = u[c];
				d[2 * c + 1] = v[c];
			}
		}
	}
	b->Unlock();
	b->SetCurrentLength(size);
	b->Release();
	in->SetSampleTime((LONGLONG)ts * 10);
	in->SetSampleDuration(10000000LL / (st->prm.fps > 0 ? (LONGLONG)st->prm.fps : 30));

	HRESULT hr = st->mft->ProcessInput(0, in, 0);
	in->Release();
	if (FAILED(hr)) {
		warning("telrisevideo: Kodieren: 0x%08x\n", (unsigned)hr);
		enc_reset(st);
		return EPROTO;
	}

	mbuf_rewind(st->out);
	for (;;) {
		IMFSample *o = nullptr;
		if (!pull_output(st->mft, &o, &hr))
			break;
		IMFMediaBuffer *ob = nullptr;
		if (SUCCEEDED(o->ConvertToContiguousBuffer(&ob))) {
			BYTE *q = nullptr;
			DWORD len = 0;
			if (SUCCEEDED(ob->Lock(&q, nullptr, &len))) {
				UINT32 key = 0;
				o->GetUINT32(MFSampleExtension_CleanPoint, &key);
				/* Kommt das Schlüsselbild ohne SPS/PPS, dann aus dem Format voranstellen */
				if (key && !st->seqhdr.empty() && !telrise_sps(q, len, st->h265))
					mbuf_write_mem(st->out, st->seqhdr.data(), st->seqhdr.size());
				if (key && !st->h265 && telrisesip_biete_h265(st->vid)) {
					struct mbuf *t = mbuf_alloc(len + 64);
					if (t && 0 == telrise_bild(t, q, len, nullptr, false, true))
						mbuf_write_mem(st->out, t->buf, t->end);
					mem_deref(t);
				}
				else {
					mbuf_write_mem(st->out, q, len);
				}
				ob->Unlock();
			}
			ob->Release();
		}
		o->Release();
	}
	if (hr != MF_E_TRANSFORM_NEED_MORE_INPUT && FAILED(hr)) {
		warning("telrisevideo: Kodierer-Ausgabe: 0x%08x\n", (unsigned)hr);
		enc_reset(st);
		return EPROTO;
	}
	if (!st->out->end)
		return 0;

	uint64_t rtp_ts = video_calc_rtp_timestamp_fix(ts);
	if (st->h265)
		return h265_packetize(rtp_ts, st->out->buf, st->out->end, st->prm.pktsize,
				      (h265_packet_h *)st->pkth, (void *)st->vid);
	return h264_packetize(rtp_ts, st->out->buf, st->out->end, st->prm.pktsize, (h264_packet_h *)st->pkth,
			      (void *)st->vid);
}


/* ---------------------------------------------------------------- Dekodierer */

}  // namespace

struct viddec_state {
	bool h265;
	const struct video *vid;
	struct mbuf *mb;       /* Annex-B des aktuellen Bildes */
	size_t frag_start;
	bool frag;
	uint16_t frag_seq;
	IMFTransform *mft;
	bool streaming;
	UINT32 w, h;           /* sichtbare Größe */
	UINT32 fw, fh;         /* Größe des Bildes in frame (w/h können schon die nächste sein) */
	UINT32 aw, ah;         /* Größe des Puffers (auf 16 aufgerundet) */
	std::vector<uint8_t> frame;   /* NV12, zuletzt dekodiert (bleibt bis zum nächsten Bild gültig) */
	unsigned n_lost;
};

namespace {

void dec_reset(struct viddec_state *st)
{
	if (st->mft && st->streaming)
		st->mft->ProcessMessage(MFT_MESSAGE_NOTIFY_END_STREAMING, 0);
	st->streaming = false;
	SafeRelease(st->mft);
}

void dec_destructor(void *arg)
{
	struct viddec_state *st = (struct viddec_state *)arg;
	dec_reset(st);
	mem_deref(st->mb);
	st->~viddec_state();
}

/* Ausgabe NV12 einstellen; Größe aus dem angebotenen Format */
HRESULT dec_set_output(struct viddec_state *st)
{
	for (DWORD i = 0;; i++) {
		IMFMediaType *t = nullptr;
		HRESULT hr = st->mft->GetOutputAvailableType(0, i, &t);
		if (FAILED(hr))
			return hr;
		GUID sub = {};
		t->GetGUID(MF_MT_SUBTYPE, &sub);
		if (sub == MFVideoFormat_NV12) {
			hr = st->mft->SetOutputType(0, t, 0);
			if (SUCCEEDED(hr)) {
				MFGetAttributeSize(t, MF_MT_FRAME_SIZE, &st->aw, &st->ah);
				st->w = st->aw;
				st->h = st->ah;
				MFVideoArea area = {};
				if (SUCCEEDED(t->GetBlob(MF_MT_MINIMUM_DISPLAY_APERTURE, (UINT8 *)&area, sizeof(area), nullptr)) &&
				    area.Area.cx > 0 && area.Area.cy > 0) {
					st->w = (UINT32)area.Area.cx;
					st->h = (UINT32)area.Area.cy;
				}
				info("telrisevideo: Dekodierer %s %ux%u\n", st->h265 ? "H265" : "H264", st->w, st->h);
			}
			t->Release();
			return hr;
		}
		t->Release();
	}
}

int dec_open(struct viddec_state *st)
{
	dec_reset(st);
	HRESULT hr = st->h265 ? hevc_mft(false, &st->mft)
		: CoCreateInstance(CLSID_CMSH264DecoderMFT, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&st->mft));
	if (FAILED(hr)) {
		warning("telrisevideo: Dekodierer fehlt (0x%08x)\n", (unsigned)hr);
		return ENODEV;
	}
	IMFAttributes *a = nullptr;
	if (SUCCEEDED(st->mft->GetAttributes(&a))) {
		a->SetUINT32(CODECAPI_AVLowLatencyMode, TRUE);
		a->Release();
	}
	IMFMediaType *it = nullptr;
	hr = MFCreateMediaType(&it);
	if (SUCCEEDED(hr)) {
		it->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
		it->SetGUID(MF_MT_SUBTYPE, st->h265 ? MFVideoFormat_HEVC : MFVideoFormat_H264);
		it->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
		/* Der HEVC-Dekodierer nennt ohne Größe kein Ausgabeformat und lehnt dann jedes Bild ab (0xc00d6d60).
		 * Die wirkliche Größe meldet er mit dem ersten Bild (MF_E_TRANSFORM_STREAM_CHANGE). */
		if (st->h265)
			MFSetAttributeSize(it, MF_MT_FRAME_SIZE, 1920, 1080);
		hr = st->mft->SetInputType(0, it, 0);
		it->Release();
	}
	if (SUCCEEDED(hr) && FAILED(dec_set_output(st)))
		info("telrisevideo: Ausgabeformat des Dekodierers erst nach dem ersten Bild\n");
	if (FAILED(hr)) {
		warning("telrisevideo: Dekodierer einrichten: 0x%08x\n", (unsigned)hr);
		dec_reset(st);
		return ENODEV;
	}
	st->mft->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
	st->mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);
	st->streaming = true;
	return 0;
}

int dec_update(struct viddec_state **vdsp, const struct vidcodec *vc, const char *fmtp, const struct video *vid)
{
	(void)fmtp;
	if (!vdsp || !vc)
		return EINVAL;
	if (*vdsp)
		return 0;
	void *mem = mem_zalloc(sizeof(struct viddec_state), dec_destructor);
	if (!mem)
		return ENOMEM;
	struct viddec_state *st = new (mem) viddec_state();
	st->h265 = 0 == str_casecmp(vc->name, "H265");
	st->vid = vid;
	st->mb = mbuf_alloc(65536);
	if (!st->mb) {
		mem_deref(st);
		return ENOMEM;
	}
	*vdsp = st;
	return 0;
}

/* Ein dekodiertes Bild in st->frame kopieren (Pufferhöhe ah, die Farbebene folgt hinter ah Zeilen) */
bool dec_copy(struct viddec_state *st, IMFSample *s)
{
	IMFMediaBuffer *mb = nullptr;
	if (FAILED(s->ConvertToContiguousBuffer(&mb)))
		return false;
	IMF2DBuffer *b2 = nullptr;
	BYTE *p = nullptr;
	LONG pitch = 0;
	DWORD len = 0;
	bool locked2d = SUCCEEDED(mb->QueryInterface(IID_PPV_ARGS(&b2))) && SUCCEEDED(b2->Lock2D(&p, &pitch));
	if (!locked2d) {
		SafeRelease(b2);
		if (SUCCEEDED(mb->Lock(&p, nullptr, &len)))
			pitch = (LONG)st->aw;
		else
			p = nullptr;
	}
	bool ok = false;
	if (p && pitch > 0) {
		unsigned w = st->w & ~1u, h = st->h & ~1u;
		st->frame.resize((size_t)w * h * 3 / 2);
		st->fw = w;
		st->fh = h;
		uint8_t *y = st->frame.data(), *uv = y + (size_t)w * h;
		const BYTE *suv = p + (size_t)pitch * st->ah;
		for (unsigned r = 0; r < h; r++)
			memcpy(y + (size_t)r * w, p + (size_t)r * pitch, w);
		for (unsigned r = 0; r < h / 2; r++)
			memcpy(uv + (size_t)r * w, suv + (size_t)r * pitch, w);
		ok = true;
	}
	if (p) {
		if (locked2d)
			b2->Unlock2D();
		else
			mb->Unlock();
	}
	SafeRelease(b2);
	mb->Release();
	return ok;
}

/* fertiges Bild (Annex-B in st->mb) dekodieren */
int dec_frame(struct viddec_state *st, struct vidframe *frame, bool *intra)
{
	const bool key = telrise_key(st->mb->buf, st->mb->end, st->h265) != nullptr;
	*intra = key;
	if (key)
		telrisesip_peer_h265(st->vid, st->h265 || telrise_sei_in(st->mb->buf, st->mb->end));

	EnsureCom();
	if (!st->mft) {
		int err = dec_open(st);
		if (err)
			return err;
	}
	IMFSample *in = new_sample((DWORD)st->mb->end);
	if (!in)
		return ENOMEM;
	IMFMediaBuffer *b = nullptr;
	BYTE *p = nullptr;
	in->GetBufferByIndex(0, &b);
	if (!b || FAILED(b->Lock(&p, nullptr, nullptr))) {
		SafeRelease(b);
		in->Release();
		return ENOMEM;
	}
	memcpy(p, st->mb->buf, st->mb->end);
	b->Unlock();
	b->SetCurrentLength((DWORD)st->mb->end);
	b->Release();
	if (key)
		in->SetUINT32(MFSampleExtension_CleanPoint, TRUE);

	HRESULT hr = st->mft->ProcessInput(0, in, 0);
	in->Release();
	if (FAILED(hr)) {
		warning("telrisevideo: Dekodieren: 0x%08x\n", (unsigned)hr);
		dec_reset(st);
		return EPROTO;
	}

	bool got = false;
	for (int guard = 0; guard < 8; guard++) {
		IMFSample *o = nullptr;
		if (pull_output(st->mft, &o, &hr)) {
			got = dec_copy(st, o) || got;
			o->Release();
			continue;
		}
		if (hr == MF_E_TRANSFORM_STREAM_CHANGE) {   /* Größe steht erst nach dem ersten Bild fest */
			hr = dec_set_output(st);
			if (SUCCEEDED(hr))
				continue;
		}
		break;
	}
	if (hr != MF_E_TRANSFORM_NEED_MORE_INPUT && FAILED(hr)) {
		warning("telrisevideo: Dekodierer-Ausgabe: 0x%08x\n", (unsigned)hr);
		dec_reset(st);
		return EPROTO;
	}
	if (!got || st->frame.empty())
		return 0;

	unsigned w = st->fw, h = st->fh;
	frame->fmt = VID_FMT_NV12;
	frame->size.w = w;
	frame->size.h = h;
	frame->data[0] = st->frame.data();
	frame->linesize[0] = (uint16_t)w;
	frame->data[1] = st->frame.data() + (size_t)w * h;
	frame->linesize[1] = (uint16_t)w;
	frame->data[2] = frame->data[3] = nullptr;
	return 0;
}

inline void frag_rewind(struct viddec_state *st)
{
	st->mb->pos = st->frag_start;
	st->mb->end = st->frag_start;
}

/* RTP -> Annex-B, wie telrisevideo.m (dec_decode_h264) */
int dec_decode(struct viddec_state *st, struct vidframe *frame, struct viddec_packet *pkt)
{
	static const uint8_t sc[3] = { 0, 0, 1 };
	struct h264_nal_header hdr;
	struct mbuf *src;
	int err;

	if (!st || !frame || !pkt || !pkt->mb)
		return EINVAL;
	src = pkt->mb;
	pkt->intra = false;
	if (st->h265) {
		bool weg = false;
		err = telrise_h265_rtp(st->mb, &st->frag_start, &st->frag, &st->frag_seq, src, pkt->hdr->seq, &weg);
		if (weg)
			return 0;
		if (err)
			goto out;
		goto fertig;
	}
	err = h264_nal_header_decode(&hdr, src);
	if (err)
		return err;
	if (st->frag && hdr.type != H264_NALU_FU_A) {
		frag_rewind(st);
		st->frag = false;
		++st->n_lost;
	}
	if (1 <= hdr.type && hdr.type <= 23) {
		--src->pos;
		err = mbuf_write_mem(st->mb, sc, 3);
		err |= mbuf_write_mem(st->mb, mbuf_buf(src), mbuf_get_left(src));
	}
	else if (hdr.type == H264_NALU_FU_A) {
		struct h264_fu fu;
		err = h264_fu_hdr_decode(&fu, src);
		if (err)
			return err;
		hdr.type = fu.type;
		if (fu.s) {
			if (st->frag) {
				frag_rewind(st);
				++st->n_lost;
			}
			st->frag_start = st->mb->pos;
			st->frag = true;
			mbuf_write_mem(st->mb, sc, 3);
			err = h264_nal_header_encode(st->mb, &hdr);
		}
		else {
			if (!st->frag || rtp_seq_diff(st->frag_seq, pkt->hdr->seq) != 1) {
				if (st->frag)
					frag_rewind(st);
				st->frag = false;
				++st->n_lost;
				return 0;
			}
		}
		err |= mbuf_write_mem(st->mb, mbuf_buf(src), mbuf_get_left(src));
		if (fu.e)
			st->frag = false;
		st->frag_seq = pkt->hdr->seq;
	}
	else if (hdr.type == H264_NALU_STAP_A) {
		err = h264_stap_decode_annexb(st->mb, src);
	}
	else {
		return EBADMSG;
	}
	if (err)
		goto out;
 fertig:
	if (!pkt->hdr->m) {
		if (st->mb->end > DECODE_MAXSZ) {
			err = ENOMEM;
			goto out;
		}
		return 0;
	}
	if (st->frag) {
		err = EPROTO;
		goto out;
	}
	err = dec_frame(st, frame, &pkt->intra);
 out:
	mbuf_rewind(st->mb);
	st->frag = false;
	return err;
}


/* ---------------------------------------------------------------- SDP */

uint32_t packetization_mode(const char *fmtp)
{
	struct pl pl, mode;
	if (!fmtp)
		return 0;
	pl_set_str(&pl, fmtp);
	return fmt_param_get(&pl, "packetization-mode", &mode) ? pl_u32(&mode) : 0;
}

/* Cisco 8845/8865 bieten H.264 nur mit packetization-mode=0 an. Lehnt die App das ab, bleibt von „H264, H265“ nur H.265
 * übrig, das Telefon schickt aber H.264: kein Bild (25.12.). Die Antwort muss dieselbe Variante nennen (RFC 6184), sonst
 * verwirft Asterisk sie. Constrained Baseline, Level 3.1 (720p30) verstehen auch die Cisco-Telefone. */
int h264_fmtp_enc(struct mbuf *mb, const struct sdp_format *fmt, bool offer, void *arg)
{
	(void)arg;
	if (!mb || !fmt)
		return 0;
	const uint32_t mode = (fmt->rparams || !offer) ? packetization_mode(fmt->rparams) : 1;
	return mbuf_printf(mb, "a=fmtp:%s packetization-mode=%u;profile-level-id=42e01f\r\n", fmt->id, mode);
}

bool h264_fmtp_cmp(const char *lfmtp, const char *rfmtp, void *arg)
{
	(void)lfmtp; (void)arg;
	return packetization_mode(rfmtp) <= 1;   /* 2 (interleaved) kann die App nicht */
}


/* ---------------------------------------------------------------- Anmeldung */

struct vidcodec vc_h264;
struct vidcodec vc_h265;
struct vidsrc *camsrc;
struct vidsrc *screensrc;
struct vidisp *disp;
bool mf_started;

}  // namespace


extern "C" {

void telrisesip_set_video_handler(telrisesip_video_h *h, void *arg)
{
	video_arg = arg;
	video_h = h;
}

int telrisesip_video_devices(char *buf, size_t size)
{
	if (!buf || !size)
		return EINVAL;
	buf[0] = '\0';
	ComScope com;
	if (FAILED(MFStartup(MF_VERSION, MFSTARTUP_LITE)))
		return ENODEV;
	std::string s;
	for (auto &c : ListCameras())
		s += Utf8(c.link.c_str()) + "\t" + Utf8(c.name.c_str()) + "\n";
	MFShutdown();
	str_ncpy(buf, s.c_str(), size);
	return 0;
}

/* Windows: filter ist ein Text ("monitor:<n>" bzw. "window:<hwnd>", siehe screen_loop) */
void telrisesip_screen_filter(void *filter)
{
	std::lock_guard<std::mutex> l(g_screen_mx);
	g_screen_spec = filter ? (const char *)filter : "";
}

void telrisesip_screen_marks(const float *data, size_t n)
{
	std::lock_guard<std::mutex> l(g_screen_mx);
	if (data && n)
		g_marks.assign(data, data + n);
	else
		g_marks.clear();
}

int telrisesip_screen_update(void *filter)
{
	telrisesip_screen_filter(filter);
	return g_screen_running > 0 ? 0 : ENOENT;
}

int telrisevideo_init(void)
{
	int err;
	if (!mf_started)
		mf_started = SUCCEEDED(MFStartup(MF_VERSION, MFSTARTUP_FULL));
	if (!mf_started) {
		warning("telrisevideo: Media Foundation fehlt – ohne Video\n");
		return 0;
	}
	memset(&vc_h264, 0, sizeof(vc_h264));
	vc_h264.name = "H264";
	vc_h264.variant = "packetization-mode=1";
	vc_h264.encupdh = enc_update;
	vc_h264.ench = enc_encode;
	vc_h264.decupdh = dec_update;
	vc_h264.dech = dec_decode;
	vc_h264.fmtp_ench = h264_fmtp_enc;
	vc_h264.fmtp_cmph = h264_fmtp_cmp;
	vidcodec_register(baresip_vidcodecl(), &vc_h264);

	/* H265 nur mit Kodierer und Dekodierer; umgeschaltet wird in telrisesip.c (telrisecodec.h) */
	memset(&vc_h265, 0, sizeof(vc_h265));
	EnsureCom();
	IMFTransform *e = nullptr, *d = nullptr;
	if (SUCCEEDED(hevc_mft(true, &e)) && SUCCEEDED(hevc_mft(false, &d))) {
		vc_h265.name = "H265";
		vc_h265.encupdh = enc_update;
		vc_h265.ench = enc_encode;
		vc_h265.decupdh = dec_update;
		vc_h265.dech = dec_decode;
		vidcodec_register(baresip_vidcodecl(), &vc_h265);
	}
	else {
		info("telrisevideo: H.265 fehlt in Windows, es bleibt H.264\n");
	}
	SafeRelease(e);
	SafeRelease(d);
	err = vidsrc_register(&camsrc, baresip_vidsrcl(), "telrisecam", cam_alloc, nullptr);
	err |= vidsrc_register(&screensrc, baresip_vidsrcl(), "telrisescreen", screen_alloc, nullptr);
	err |= vidisp_register(&disp, baresip_vidispl(), "telrisedisp", disp_alloc, nullptr, disp_disp, nullptr);
	return err;
}

void telrisevideo_close(void)
{
	camsrc = (struct vidsrc *)mem_deref(camsrc);
	screensrc = (struct vidsrc *)mem_deref(screensrc);
	disp = (struct vidisp *)mem_deref(disp);
	if (vc_h264.name)
		vidcodec_unregister(&vc_h264);
	if (vc_h265.name) {
		vidcodec_unregister(&vc_h265);
		vc_h265.name = nullptr;
	}
	if (mf_started) {
		MFShutdown();
		mf_started = false;
	}
}

}  // extern "C"
