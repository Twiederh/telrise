// recording.cpp – Aufnahme-Knopf für das laufende Gespräch (wie RecordingController.swift):
//   1. Externe Gespräche: telrise-recorder (SIPREC am Trunk) – Ein/Aus über telrise, für Softphone und Tischtelefon.
//   2. Interne Gespräche im Softphone: lokale Aufnahme in der App (WAV), wenn in den Einstellungen eingeschaltet.
#include "features.h"
#include "app.h"
#include "http.h"
#include "json.h"
#include "settings.h"
#include "sip.h"
#include "sprache.h"
#include <shlobj.h>

namespace {

RecState g_state;
std::string g_ext, g_localCall;
bool g_tracking = false;
bool g_polling = false;
int g_generation = 0;
ULONGLONG g_lastPoll = 0;

void FallbackLocal()
{
	const Call *c = g_localCall.empty() ? nullptr : g_sip.find(g_localCall);
	if (c && g_settings.localRecording && g_settings.recordingAllowed) {
		g_state.source = RecSource::Local;
		g_state.id = c->id;
		if (!g_state.busy)
			g_state.on = c->recording;
	} else {
		g_state.source = RecSource::None;
		g_state.id.clear();
		g_state.on = false;
		if (g_state.message.empty())
			g_state.message = g_localCall.empty() ? T("Aufnahme nur bei externen Gesprächen (telrise-recorder)")
			                                      : T("Lokale Aufnahme ist ausgeschaltet");
	}
}

void Poll()
{
	g_lastPoll = GetTickCount64();
	if (!g_settings.recordingAllowed) {
		if (g_state.source == RecSource::Local && g_state.on)
			g_sip.SetLocalRecording(g_state.id, false);
		g_state = RecState();
		return;
	}
	if (!g_settings.hasTelrise() || g_ext.empty()) {
		FallbackLocal();
		return;
	}
	if (g_polling)
		return;
	g_polling = true;
	int gen = g_generation;
	std::string ext = g_ext;
	RunInBackground([gen, ext] {
		HttpResult r = ClientAPI::Calls(ext);
		RunOnMain([gen, r] {
			g_polling = false;
			if (gen != g_generation || !g_tracking)
				return;
			const Json &calls = r.json["calls"];
			if (r.ok() && !calls.arr.empty()) {
				const Json &c = calls.arr.front();
				g_state.source = RecSource::Server;
				g_state.id = c["id"].s();
				if (!g_state.busy)
					g_state.on = c["recording"].truthy();
				g_state.message.clear();
			} else {
				if (!r.ok())
					g_state.message = r.error;
				FallbackLocal();
			}
			ToastUpdate();
		});
	});
}

} // namespace

std::wstring RecordingsFolder()
{
	PWSTR music = nullptr;
	std::wstring dir;
	if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Music, KF_FLAG_CREATE, nullptr, &music)))
		dir = std::wstring(music) + L"\\Telrise Softphone Aufnahmen";
	else
		dir = g_app.dataDir + L"\\Aufnahmen";
	CoTaskMemFree(music);
	CreateDirectoryW(dir.c_str(), nullptr);
	return dir;
}

void RecordingTrack(const std::string &ext, const std::string &localCallId)
{
	if (g_tracking && ext == g_ext && localCallId == g_localCall) {
		if (GetTickCount64() - g_lastPoll >= 2000)
			Poll();
		return;
	}
	g_tracking = true;
	g_generation++;
	g_polling = false;
	g_ext = ext;
	g_localCall = localCallId;
	g_state = RecState();
	Poll();
}

void RecordingStop()
{
	if (!g_tracking)
		return;
	g_tracking = false;
	g_generation++;
	g_state = RecState();
	g_ext.clear();
	g_localCall.clear();
}

const RecState &RecordingState() { return g_state; }

void RecordingToggle()
{
	bool want = !g_state.on;
	switch (g_state.source) {
	case RecSource::None:
		return;
	case RecSource::Local:
		g_sip.SetLocalRecording(g_state.id, want);
		if (const Call *c = g_sip.find(g_state.id))
			g_state.on = c->recording;
		break;
	case RecSource::Server: {
		g_state.busy = true;
		g_state.on = want;
		int gen = g_generation;
		std::string id = g_state.id, ext = g_ext;
		RunInBackground([gen, id, ext, want] {
			HttpResult r = ClientAPI::SetRecording(id, ext, want);
			RunOnMain([gen, r, want] {
				if (gen != g_generation)
					return;
				g_state.busy = false;
				if (!r.ok()) {
					g_state.on = !want;
					g_state.message = r.error;
					Log(TF("Aufnahme: {0}", { r.error }));
				} else {
					Log(TF("Aufnahme (telrise-recorder) {0}", { (want ? T("ein") : T("aus")) }));
				}
				ToastUpdate();
			});
		});
		break;
	}
	}
	ToastUpdate();
}
