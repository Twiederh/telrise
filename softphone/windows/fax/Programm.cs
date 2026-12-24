// Programm.cs – „Telrise Fax“ für Windows: Symbol im Infobereich, wartet auf Druckaufträge.
//   ohne Angabe      starten bzw. beim laufenden Programm die Einstellungen öffnen
//   --hintergrund    Start bei der Anmeldung, ohne Fenster
//   --neu            nach der Installation: ein laufendes älteres Programm ablösen
//   --drucker-an / --drucker-aus   Drucker anlegen/entfernen, ruft das MSI mit Systemrechten auf
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

namespace Telrise.Fax
{
    static class Programm
    {
        public static readonly Icon Symbol = new Icon(Assembly.GetExecutingAssembly().GetManifestResourceStream("fax.ico"));
        static NotifyIcon leiste;
        static Einstellungsfenster einstellungen;
        static readonly List<Form> offen = new List<Form>();

        [STAThread]
        static int Main(string[] a)
        {
            var was = a.Length > 0 ? a[0] : "";
            if (was == "--drucker-an") return Drucker.Einrichten(true);
            if (was == "--drucker-aus") { AndereBeenden(); return Drucker.Einrichten(false); }

            bool neu, x;
            var zeigen = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\TelriseFaxZeigen", out x);
            var ende = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\TelriseFaxEnde", out x);
            var einmal = new Mutex(true, @"Local\TelriseFax", out neu);
            if (!neu)
            {
                if (was != "--neu") { if (was == "") zeigen.Set(); return 0; }
                ende.Set();
                try { neu = einmal.WaitOne(15000); } catch (AbandonedMutexException) { neu = true; }
                if (!neu) return 0;                     // dort ist noch ein Fax offen: Die neue Fassung läuft ab der nächsten Anmeldung
            }
            ende.Reset();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var faden = new Control();
            var h = faden.Handle;                       // erzeugt das Fenster, damit BeginInvoke geht
            GC.KeepAlive(h);
            leiste = new NotifyIcon { Icon = Symbol, Text = "Telrise Fax", Visible = true, ContextMenuStrip = new ContextMenuStrip() };
            leiste.ContextMenuStrip.Items.Add(Sprache.T("Einstellungen …", "Settings …"), null, (s, e) => EinstellungenZeigen());
            leiste.ContextMenuStrip.Items.Add(Sprache.T("Beenden", "Quit"), null, (s, e) => Application.Exit());
            leiste.DoubleClick += (s, e) => EinstellungenZeigen();
            ThreadPool.RegisterWaitForSingleObject(zeigen, (s, t) => faden.BeginInvoke((Action)EinstellungenZeigen), null, -1, false);
            ThreadPool.RegisterWaitForSingleObject(ende, (s, t) => faden.BeginInvoke((Action)(() => { if (offen.Count == 0) Application.Exit(); })), null, -1, false);
            Drucker.Lauschen(
                d => faden.BeginInvoke((Action)(() => Angekommen(d))),
                () => faden.BeginInvoke((Action)(() => Blase(Sprache.T("Das Dokument ist zu groß für ein Fax (höchstens 50 MB).", "The document is too large for a fax (50 MB at most)."), true))));
            if (was != "--hintergrund" && (was == "" || !Einstellung.Da)) EinstellungenZeigen();
            Application.Run();
            leiste.Visible = false;
            GC.KeepAlive(einmal);
            return 0;
        }

        static void Angekommen(byte[] d)
        {
            if (!Drucker.IstPdf(d)) { Blase(Sprache.T("Der Druckauftrag enthält kein lesbares PDF.", "The print job does not contain a readable PDF."), true); return; }
            var f = new Druckfenster(d);
            offen.Add(f);
            f.FormClosed += (s, e) => offen.Remove(f);
            f.NachVorn();
        }

        public static void EinstellungenZeigen()
        {
            if (einstellungen == null || einstellungen.IsDisposed) einstellungen = new Einstellungsfenster();
            einstellungen.NachVorn();
        }

        public static void Blase(string text, bool fehler)
        {
            if (leiste != null) leiste.ShowBalloonTip(10000, "Telrise Fax", text, fehler ? ToolTipIcon.Warning : ToolTipIcon.Info);
        }

        /// <summary>Beim Entfernen: laufende Exemplare aus demselben Programmordner beenden</summary>
        static void AndereBeenden()
        {
            var ich = Process.GetCurrentProcess();
            foreach (var p in Process.GetProcessesByName(ich.ProcessName))
                try
                {
                    if (p.Id != ich.Id && string.Equals(p.MainModule.FileName, ich.MainModule.FileName, StringComparison.OrdinalIgnoreCase)) { p.Kill(); p.WaitForExit(5000); }
                }
                catch (Exception) { }
        }
    }
}
