// main.cpp – Start von Telrise Softphone für Windows: eine Instanz, Infobereich, baresip.
//   Telrise.exe                 starten (bzw. Fenster der laufenden Instanz zeigen, z. B. Klick auf den
//                                angehefteten Taskleisten-Knopf)
//   Telrise.exe tel:+49...      wählen (tel:, sip:, callto:)
//   Telrise.exe telrise://setup?…  Einrichtung aus telrise übernehmen (QR-Code/Mail, mit Rückfrage)
//   Telrise.exe --autostart     beim Anmelden an Windows (Fenster nur minimiert in der Taskleiste)
#include "app.h"
#include "sprache.h"
#include "settings.h"
#include "sip.h"
#include "features.h"
#include <commctrl.h>
#include <shellapi.h>
#include <shlobj.h>
#include <objbase.h>
#include "../res/resource.h"

bool CreateMainWindow();
void HandleCommandLine(const std::wstring &arg);

static std::wstring FirstArg()
{
	int argc = 0;
	LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
	std::wstring a = argc > 1 && argv ? argv[1] : L"";
	if (argv)
		LocalFree(argv);
	return a;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE, LPWSTR, int)
{
	std::wstring arg = FirstArg();

	// Nur eine Instanz: Argument (z.B. tel:-Link) an die laufende weitergeben
	HANDLE mutex = CreateMutexW(nullptr, TRUE, L"Local\\Telrise.Instance");
	bool laeuft = GetLastError() == ERROR_ALREADY_EXISTS;
	if (arg == L"--neustart") {   // AppNeustart: die alte Instanz meldet sich noch ab
		for (int i = 0; laeuft && i < 150; i++) {
			CloseHandle(mutex);
			Sleep(200);
			mutex = CreateMutexW(nullptr, TRUE, L"Local\\Telrise.Instance");
			laeuft = GetLastError() == ERROR_ALREADY_EXISTS;
		}
		arg.clear();
	}
	if (laeuft) {
		HWND other = FindWindowW(L"TelriseMain", nullptr);
		if (other) {
			if (arg == L"--autostart")
				return 0;
			COPYDATASTRUCT cd{ 0x54454C52, (DWORD)((arg.size() + 1) * sizeof(wchar_t)), (PVOID)arg.c_str() };
			DWORD_PTR res;
			AllowSetForegroundWindow(ASFW_ANY);
			SendMessageTimeoutW(other, WM_COPYDATA, 0, (LPARAM)&cd, SMTO_ABORTIFHUNG, 3000, &res);
		}
		return 0;
	}

	CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
	SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
	INITCOMMONCONTROLSEX icc{ sizeof(icc), ICC_STANDARD_CLASSES | ICC_LISTVIEW_CLASSES | ICC_TAB_CLASSES };
	InitCommonControlsEx(&icc);

	g_app.inst = inst;
	wchar_t exe[MAX_PATH];
	GetModuleFileNameW(nullptr, exe, MAX_PATH);
	g_app.exeDir = exe;
	g_app.exeDir.erase(g_app.exeDir.find_last_of(L'\\'));
	PWSTR appdata = nullptr;
	if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_RoamingAppData, 0, nullptr, &appdata))) {
		g_app.dataDir = std::wstring(appdata) + L"\\Telrise Softphone";
		CoTaskMemFree(appdata);
		CreateDirectoryW(g_app.dataDir.c_str(), nullptr);
	}
	g_app.buildText = std::string("Build ") + TELRISE_BUILD_NUMBER + " (" + TELRISE_BUILD_HASH + ")";

	g_app.icon = (HICON)LoadImageW(inst, MAKEINTRESOURCEW(IDI_APP), IMAGE_ICON, GetSystemMetrics(SM_CXICON),
	                               GetSystemMetrics(SM_CYICON), 0);
	g_app.iconSmall = (HICON)LoadImageW(inst, MAKEINTRESOURCEW(IDI_APP), IMAGE_ICON, GetSystemMetrics(SM_CXSMICON),
	                                    GetSystemMetrics(SM_CYSMICON), 0);
	NONCLIENTMETRICSW ncm{ sizeof(ncm) };
	SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, sizeof(ncm), &ncm, 0);
	LOGFONTW lf = ncm.lfMessageFont;
	g_app.font = CreateFontIndirectW(&lf);
	lf.lfWeight = FW_SEMIBOLD;
	g_app.fontBold = CreateFontIndirectW(&lf);
	lf.lfHeight = lf.lfHeight * 3 / 2;
	g_app.fontBig = CreateFontIndirectW(&lf);

	g_settings.load();
	SpracheSetzen(g_settings.spracheGewaehlt());   // vor allen Fenstern und Threads
	Log(TF("Start {0}", { g_app.buildText }));
	RegisterUrlHandlers();
	ApplyAutostart(g_settings.autostart);

	if (!CreateMainWindow()) {
		MessageBoxW(nullptr, T(L"Das Hauptfenster konnte nicht erstellt werden."), L"Telrise Softphone", MB_ICONERROR);
		return 1;
	}
	g_sip.Start();
	TastaturStart();
	// Hauptfenster „Anrufe“ mit Knopf in der Taskleiste (anheften: Rechtsklick → An Taskleiste anheften)
	ShowDialpadAtStart(!arg.empty());
	// Einrichtungs-Link (telrise://setup) auch bei noch leerer Einrichtung annehmen: das ist das Onboarding
	bool setupLink = _wcsnicmp(arg.c_str(), L"telrise://setup", 16) == 0;
	if (setupLink)
		HandleCommandLine(arg);
	if (!g_settings.hasTelrise() || g_settings.extensionNumber.empty() || g_settings.deviceLabel.empty())
		ShowSettings();
	else if (!setupLink && !arg.empty() && arg != L"--autostart")
		HandleCommandLine(arg);

	MSG msg;
	while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
		// Strg+D (Wähltastatur) funktioniert in allen eigenen Fenstern
		if (msg.message == WM_KEYDOWN && msg.wParam == 'D' && (GetKeyState(VK_CONTROL) & 0x8000)) {
			ShowDialpad();
			continue;
		}
		HWND root = GetAncestor(msg.hwnd, GA_ROOT);
		if (root && IsDialogMessageW(root, &msg))
			continue;
		TranslateMessage(&msg);
		DispatchMessageW(&msg);
	}
	CloseHandle(mutex);
	CoUninitialize();
	// Nicht über die CRT-Aufräumroutinen gehen: losgelöste Threads (Long-Poll in WinHTTP) können dort
	// den Prozess festhalten. baresip ist schon beendet, das Protokoll geschrieben.
	TerminateProcess(GetCurrentProcess(), 0);
	return 0;
}
