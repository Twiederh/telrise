@preconcurrency import AVFoundation
import SwiftUI
import UIKit

extension ClientAPI {
    /// geraet/nummer: dieses Telefon ist in Telrise schon eingetragen
    struct ScanAntwort: Decodable { var mac: String; var geraet: String; var nummer: String }

    /// Gescannte MAC-Adresse an die Webseite übergeben (nur freigeschaltete Geräte)
    static func adminMac(device: String, mac: String, typ: String) async throws -> ScanAntwort {
        try await load(try request("/client/v1/admin/mac", method: "POST", body: ["device": device, "mac": mac, "typ": typ]), as: ScanAntwort.self)
    }
}

/// Tab „Admin“: Barcode eines Cisco-Telefons scannen, die Webseite von Telrise übernimmt die MAC-Adresse ins Formular.
/// Sichtbar nur, wenn ein Administrator dieses Gerät freigeschaltet hat (geprüft wird bei jedem Aufruf in telrise).
struct AdminView: View {
    let aktiv: Bool
    @EnvironmentObject private var sip: SIPManager
    @EnvironmentObject private var settings: PhoneSettings
    @StateObject private var scanner = BarcodeScanner()
    @State private var verlauf: [Eintrag] = []
    @State private var vonHand = ""
    @State private var fehler: String?
    @State private var sendet = false

    private struct Eintrag: Identifiable { let id = UUID(); let mac: String; let typ: String; let text: String; let neu: Bool }

    /// Im Gespräch gehört die Kamera dem Videoanruf
    private var kameraAn: Bool { aktiv && sip.calls.isEmpty }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    kamera.listRowInsets(EdgeInsets())
                } footer: {
                    Text("Barcode der MAC-Adresse auf dem Etikett des Telefons oder der Verpackung ins Bild halten. In Telrise den Tab „Cisco-Telefone“ öffnen: Dort erscheint die Adresse im Formular.")
                }
                Section("Von Hand") {
                    HStack {
                        TextField("MAC-Adresse", text: $vonHand)
                            .textInputAutocapitalization(.characters).autocorrectionDisabled().font(.body.monospaced())
                            .onSubmit { handSenden() }
                        Button("Senden") { handSenden() }.disabled(Etikett.mac(vonHand) == nil || sendet)
                    }
                }
                if let fehler { Section { Text(fehler).foregroundStyle(.red) } }
                if !verlauf.isEmpty {
                    Section {
                        ForEach(verlauf) { e in
                            HStack {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(e.mac + (e.typ.isEmpty ? "" : "  ·  " + (e.typ == "ata" ? "ATA" : e.typ))).font(.body.monospaced())
                                    Label(e.text, systemImage: e.neu ? "checkmark.circle" : "info.circle")
                                        .font(.caption).foregroundStyle(e.neu ? .green : .secondary)
                                }
                                Spacer()
                                Button { entfernen(e.id) } label: {
                                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary).frame(width: 44, height: 44).contentShape(Rectangle())
                                }
                                .buttonStyle(.plain).accessibilityLabel("Aus der Liste entfernen")
                            }
                        }
                        .onDelete { verlauf.remove(atOffsets: $0) }
                    } header: {
                        HStack {
                            Text("Gescannt")
                            Spacer()
                            Button("Liste leeren") { withAnimation { verlauf = [] } }.font(.caption).textCase(nil)
                        }
                    }
                }
            }
            .navigationTitle("Admin")
        }
        .onChange(of: kameraAn, initial: true) { _, an in an ? scanner.start() : scanner.stop() }
        .onDisappear { scanner.stop() }
        .onAppear { scanner.gefunden = { mac, typ in senden(mac, typ) } }
    }

    @ViewBuilder private var kamera: some View {
        ZStack {
            Color.black
            if !sip.calls.isEmpty {
                hinweis(L("Während eines Gesprächs ist der Scanner aus."))
            } else if let grund = scanner.grund {
                hinweis(grund)
            } else {
                ScannerBild(scanner: scanner)
                RoundedRectangle(cornerRadius: 10).stroke(.white.opacity(0.8), lineWidth: 2).padding(.horizontal, 28).padding(.vertical, 70)
                if sendet { ProgressView().tint(.white) }
                if scanner.lichtMoeglich {
                    Button { scanner.licht.toggle() } label: {
                        Image(systemName: scanner.licht ? "flashlight.on.fill" : "flashlight.off.fill").padding(10).background(.ultraThinMaterial, in: Circle())
                    }
                    .buttonStyle(.plain).accessibilityLabel("Licht")
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing).padding(12)
                }
            }
        }
        .frame(height: 260)
    }

    private func hinweis(_ text: String) -> some View {
        Text(text).foregroundStyle(.white).font(.callout).multilineTextAlignment(.center).padding()
    }

    private func entfernen(_ id: UUID) { withAnimation { verlauf.removeAll { $0.id == id } } }

    private func handSenden() {
        guard let mac = Etikett.mac(vonHand) else { return }
        senden(mac, "")
    }

    private func senden(_ mac: String, _ typ: String) {
        guard !sendet else { return }
        sendet = true
        fehler = nil
        Task { @MainActor in
            defer { sendet = false }
            do {
                let a = try await ClientAPI.adminMac(device: settings.deviceLabel, mac: mac, typ: typ)
                let neu = a.geraet.isEmpty
                UINotificationFeedbackGenerator().notificationOccurred(neu ? .success : .warning)
                verlauf.removeAll { $0.mac == a.mac }
                let e = Eintrag(mac: a.mac, typ: typ, text: neu ? L("An die Webseite übergeben") : L("Schon eingetragen: \(a.geraet) (\(a.nummer))"), neu: neu)
                verlauf.insert(e, at: 0)
                vonHand = ""
                // Ein schon eingetragenes Telefon ist nur ein Hinweis, er verschwindet von selbst
                if !neu {
                    Task { @MainActor in
                        try? await Task.sleep(for: .seconds(15))
                        entfernen(e.id)
                    }
                }
            } catch {
                UINotificationFeedbackGenerator().notificationOccurred(.error)
                fehler = error.localizedDescription
                scanner.vergessen()          // dasselbe Etikett darf noch einmal
            }
        }
    }
}

/// Kamera mit Barcode-Erkennung. Meldet eine MAC-Adresse einmal, solange dasselbe Etikett im Bild ist.
@MainActor
final class BarcodeScanner: NSObject, ObservableObject, AVCaptureMetadataOutputObjectsDelegate {
    @Published private(set) var grund: String?
    @Published private(set) var lichtMoeglich = false
    @Published var licht = false { didSet { if licht != oldValue { lichtSetzen() } } }
    var gefunden: ((String, String) -> Void)?

    let session = AVCaptureSession()
    private(set) var kamera: AVCaptureDevice?
    private let queue = DispatchQueue(label: "org.telrise.barcode")
    private var eingerichtet = false, soll = false
    private var letzte = "", letzteZeit = Date.distantPast
    private var typ = "", typZeit = Date.distantPast
    private var wartet = false

    func start() {
        soll = true
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized: los()
        case .notDetermined:
            Task { @MainActor in
                if await AVCaptureDevice.requestAccess(for: .video) { if soll { los() } } else { keinZugriff() }
            }
        default: keinZugriff()
        }
    }

    func stop() {
        soll = false
        licht = false
        let s = session
        queue.async { if s.isRunning { s.stopRunning() } }
    }

    func vergessen() { letzte = "" }

    private func keinZugriff() { grund = L("Kein Zugriff auf die Kamera. In den iOS-Einstellungen für Telrise Softphone erlauben oder die MAC-Adresse unten eintippen.") }

    private func los() {
        if !eingerichtet {
            // Kameras mit Makro zuerst: Das Etikett ist klein und nah
            let k = AVCaptureDevice.DiscoverySession(deviceTypes: [.builtInTripleCamera, .builtInDualWideCamera, .builtInWideAngleCamera],
                                                     mediaType: .video, position: .back).devices.first
            guard let k, let ein = try? AVCaptureDeviceInput(device: k) else {
                grund = L("Dieses Gerät hat keine passende Kamera. Bitte die MAC-Adresse unten eintippen.")
                return
            }
            let aus = AVCaptureMetadataOutput()
            session.beginConfiguration()
            session.sessionPreset = .hd1920x1080
            guard session.canAddInput(ein), session.canAddOutput(aus) else {
                session.commitConfiguration()
                grund = L("Die Kamera lässt sich nicht öffnen.")
                return
            }
            session.addInput(ein)
            session.addOutput(aus)
            aus.setMetadataObjectsDelegate(self, queue: .main)
            // ohne EAN/UPC: Die Artikelnummer der Verpackung hat auch zwölf Ziffern
            let arten: [AVMetadataObject.ObjectType] = [.code128, .code39, .code39Mod43, .code93, .qr, .dataMatrix, .pdf417]
            aus.metadataObjectTypes = arten.filter(aus.availableMetadataObjectTypes.contains)
            session.commitConfiguration()
            if (try? k.lockForConfiguration()) != nil {
                if let f = k.virtualDeviceSwitchOverVideoZoomFactors.first { k.videoZoomFactor = CGFloat(truncating: f) }
                if k.isFocusModeSupported(.continuousAutoFocus) { k.focusMode = .continuousAutoFocus }
                k.unlockForConfiguration()
            }
            kamera = k
            lichtMoeglich = k.hasTorch
            eingerichtet = true
        }
        grund = nil
        let s = session
        queue.async { if !s.isRunning { s.startRunning() } }
    }

    private func lichtSetzen() {
        guard let k = kamera, k.hasTorch, (try? k.lockForConfiguration()) != nil else { return }
        k.torchMode = licht ? .on : .off
        k.unlockForConfiguration()
    }

    nonisolated func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objekte: [AVMetadataObject], from connection: AVCaptureConnection) {
        let texte = objekte.compactMap { ($0 as? AVMetadataMachineReadableCodeObject)?.stringValue }
        MainActor.assumeIsolated { lesen(texte) }        // delegate-Queue ist die Hauptqueue
    }

    private func lesen(_ texte: [String]) {
        guard soll else { return }
        if let t = texte.compactMap(Etikett.typ).first { typ = t; typZeit = Date() }
        guard let mac = texte.compactMap(Etikett.mac).first else { return }
        if mac == letzte, Date().timeIntervalSince(letzteZeit) < 5 { letzteZeit = Date(); return }     // noch dasselbe Etikett
        guard !wartet else { return }
        wartet = true
        letzte = mac
        letzteZeit = Date()
        // das Modell steht in einem eigenen Barcode daneben und kommt oft ein paar Bilder später
        Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(500))
            wartet = false
            guard soll else { return }
            gefunden?(mac, Date().timeIntervalSince(typZeit) < 3 ? typ : "")
            typ = ""
        }
    }
}

/// Vorschaubild, folgt der Drehung des Geräts
private struct ScannerBild: UIViewRepresentable {
    let scanner: BarcodeScanner

    final class Ansicht: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var ebene: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
        private var drehung: AVCaptureDevice.RotationCoordinator?
        private var beobachter: NSKeyValueObservation?

        func verbinden(_ k: AVCaptureDevice?) {
            guard drehung == nil, let k else { return }
            let d = AVCaptureDevice.RotationCoordinator(device: k, previewLayer: ebene)
            drehung = d
            beobachter = d.observe(\.videoRotationAngleForHorizonLevelPreview, options: [.initial, .new]) { [weak self] d, _ in
                let winkel = d.videoRotationAngleForHorizonLevelPreview
                DispatchQueue.main.async {
                    if let c = self?.ebene.connection, c.isVideoRotationAngleSupported(winkel) { c.videoRotationAngle = winkel }
                }
            }
        }
    }

    func makeUIView(context: Context) -> Ansicht {
        let a = Ansicht()
        a.ebene.videoGravity = .resizeAspectFill
        a.ebene.session = scanner.session
        a.verbinden(scanner.kamera)
        return a
    }

    func updateUIView(_ a: Ansicht, context: Context) { a.verbinden(scanner.kamera) }
}
