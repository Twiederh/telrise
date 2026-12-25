// audio_devices.cpp – Audiogeräte (WASAPI) mit Anzeigenamen. Die ID ist dieselbe, die baresips Modul „wasapi“
// erwartet (IMMDevice::GetId).
#include "app.h"
#include "features.h"
#include <initguid.h>
#include <mmdeviceapi.h>
#include <functiondiscoverykeys_devpkey.h>

struct AudioDevice {
	std::string id, name;
};

std::vector<AudioDevice> ListAudioDevices(bool capture)
{
	std::vector<AudioDevice> r;
	IMMDeviceEnumerator *en = nullptr;
	if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator), (void **)&en)))
		return r;
	IMMDeviceCollection *col = nullptr;
	if (SUCCEEDED(en->EnumAudioEndpoints(capture ? eCapture : eRender, DEVICE_STATE_ACTIVE, &col))) {
		UINT n = 0;
		col->GetCount(&n);
		for (UINT i = 0; i < n; i++) {
			IMMDevice *d = nullptr;
			if (FAILED(col->Item(i, &d)))
				continue;
			LPWSTR id = nullptr;
			IPropertyStore *ps = nullptr;
			AudioDevice a;
			if (SUCCEEDED(d->GetId(&id))) {
				a.id = U(id);
				CoTaskMemFree(id);
			}
			if (SUCCEEDED(d->OpenPropertyStore(STGM_READ, &ps))) {
				PROPVARIANT v;
				PropVariantInit(&v);
				if (SUCCEEDED(ps->GetValue(PKEY_Device_FriendlyName, &v)) && v.vt == VT_LPWSTR)
					a.name = U(v.pwszVal);
				PropVariantClear(&v);
				ps->Release();
			}
			d->Release();
			if (!a.id.empty())
				r.push_back(a.name.empty() ? AudioDevice{ a.id, a.id } : a);
		}
		col->Release();
	}
	en->Release();
	return r;
}

// Gerät für die Tasten Hörer, Headset und Lautsprecher der Logitech-Tastatur: nach Bauform (Windows) und Name. Viele
// Telefonhörer melden sich als Headset, deshalb zählt dort der Name. Leer = nicht angeschlossen.
namespace {
struct Endpunkt { std::string id, geraet; UINT form = 0; bool hoerer = false; };

std::vector<Endpunkt> Endpunkte(EDataFlow richtung)
{
	std::vector<Endpunkt> r;
	IMMDeviceEnumerator *en = nullptr;
	if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator), (void **)&en)))
		return r;
	IMMDeviceCollection *col = nullptr;
	if (SUCCEEDED(en->EnumAudioEndpoints(richtung, DEVICE_STATE_ACTIVE, &col))) {
		UINT n = 0;
		col->GetCount(&n);
		for (UINT i = 0; i < n; i++) {
			IMMDevice *d = nullptr;
			LPWSTR id = nullptr;
			IPropertyStore *ps = nullptr;
			if (FAILED(col->Item(i, &d)))
				continue;
			Endpunkt e;
			if (SUCCEEDED(d->GetId(&id))) {
				e.id = U(id);
				CoTaskMemFree(id);
			}
			if (SUCCEEDED(d->OpenPropertyStore(STGM_READ, &ps))) {
				PROPVARIANT v;
				PropVariantInit(&v);
				if (SUCCEEDED(ps->GetValue(PKEY_DeviceInterface_FriendlyName, &v)) && v.vt == VT_LPWSTR) {
					e.geraet = U(v.pwszVal);
					CharLowerW(v.pwszVal);
					e.hoerer = wcsstr(v.pwszVal, L"handset") != nullptr;
				}
				PropVariantClear(&v);
				if (SUCCEEDED(ps->GetValue(PKEY_AudioEndpoint_FormFactor, &v)) && v.vt == VT_UI4)
					e.form = v.ulVal;
				PropVariantClear(&v);
				ps->Release();
			}
			d->Release();
			if (e.form == Handset)
				e.hoerer = true;
			if (!e.id.empty())
				r.push_back(e);
		}
		col->Release();
	}
	en->Release();
	return r;
}
} // namespace

bool TonGeraet(TonArt art, std::string &mikrofon, std::string &ausgabe)
{
	auto passt = [art](const Endpunkt &e) {
		bool kopf = e.form == Headset || e.form == Headphones;
		return art == TonArt::Hoerer ? e.hoerer : art == TonArt::Headset ? kopf && !e.hoerer : e.form == Speakers && !e.hoerer;
	};
	std::string geraet;
	mikrofon.clear();
	ausgabe.clear();
	for (auto &e : Endpunkte(eRender))
		if (passt(e)) {
			ausgabe = e.id;
			geraet = e.geraet;
			break;
		}
	if (ausgabe.empty())
		return false;
	// Mikrofon desselben Geräts, beim Lautsprecher sonst eines, das nicht zu Hörer oder Headset gehört (z. B. Webcam)
	auto mikros = Endpunkte(eCapture);
	for (auto &e : mikros)
		if (e.geraet == geraet)
			mikrofon = e.id;
	if (mikrofon.empty() && art == TonArt::Lautsprecher)
		for (auto &e : mikros)
			if (mikrofon.empty() && !e.hoerer && e.form != Headset)
				mikrofon = e.id;
	return true;
}
