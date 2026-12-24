// Fenster.cs – Fenster zu einem Druckauftrag (Zielnummer, eigenes Fax, Ergebnis) und Einstellungen.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Windows.Forms;

namespace Telrise.Fax
{
    class Grundfenster : Form
    {
        protected readonly TableLayoutPanel Raster = new TableLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, ColumnCount = 2, Padding = new Padding(14) };
        protected readonly Label Stand = new Label { AutoSize = true, MaximumSize = new Size(420, 0), Margin = new Padding(3, 8, 3, 8) };
        protected readonly FlowLayoutPanel Knoepfe = new FlowLayoutPanel { AutoSize = true, FlowDirection = FlowDirection.RightToLeft, Dock = DockStyle.Fill, Margin = new Padding(0, 6, 0, 0) };

        protected Grundfenster(string titel)
        {
            Font = SystemFonts.MessageBoxFont;
            AutoScaleMode = AutoScaleMode.Font;
            Text = titel;
            Icon = Programm.Symbol;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            AutoSize = true;
            AutoSizeMode = AutoSizeMode.GrowAndShrink;
            Controls.Add(Raster);
        }
        protected void Zeile(string text, Control c)
        {
            Raster.Controls.Add(new Label { Text = text, AutoSize = true, Anchor = AnchorStyles.Left, Margin = new Padding(3, 7, 12, 7) });
            c.Anchor = AnchorStyles.Left | AnchorStyles.Right;
            Raster.Controls.Add(c);
        }
        protected void Breit(Control c) { Raster.Controls.Add(c); Raster.SetColumnSpan(c, 2); }
        protected static Button Knopf(string text, Action a)
        {
            var b = new Button { Text = text, AutoSize = true, Padding = new Padding(8, 2, 8, 2) };
            b.Click += (s, e) => a();
            return b;
        }
        protected void Melden(string t, bool fehler) { Stand.Text = t; Stand.ForeColor = fehler ? Color.Firebrick : SystemColors.ControlText; }

        public void NachVorn()
        {
            Show();
            if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
            // Windows lässt ein Programm im Hintergrund sein Fenster nicht einfach aktivieren
            TopMost = true; Activate(); BringToFront(); TopMost = false;
        }
    }

    class Druckfenster : Grundfenster
    {
        readonly byte[] pdf;
        readonly string titel;
        readonly TextBox an = new TextBox { Width = 300 };
        readonly ComboBox von = new ComboBox { Width = 300, DropDownStyle = ComboBoxStyle.DropDownList };
        readonly Button senden, zu;
        bool laeuft, fertig, laedt;
        string vorschau;

        public Druckfenster(byte[] pdf) : base("Telrise Fax")
        {
            this.pdf = pdf;
            titel = Drucker.Titel(pdf);
            var ansehen = new LinkLabel { Text = Sprache.T("Ansehen", "View"), AutoSize = true, Margin = new Padding(3, 7, 3, 7) };
            ansehen.LinkClicked += (s, e) => Ansehen();
            var dok = new FlowLayoutPanel { AutoSize = true, WrapContents = false, Margin = new Padding(0) };
            dok.Controls.Add(new Label { Text = titel, AutoEllipsis = true, AutoSize = true, MaximumSize = new Size(250, 20), Margin = new Padding(3, 7, 3, 7), UseMnemonic = false });
            dok.Controls.Add(ansehen);
            Zeile(Sprache.T("Dokument", "Document"), dok);
            Zeile(Sprache.T("Faxnummer des Empfängers", "Recipient's fax number"), an);
            Zeile(Sprache.T("Senden von", "Send from"), von);
            Breit(new Label { AutoSize = true, ForeColor = SystemColors.GrayText, Text = Sprache.T("Farbige Seiten werden für das Fax in Schwarzweiß umgewandelt.", "Colour pages are converted to black and white for the fax.") });
            Breit(Stand);
            senden = Knopf(Sprache.T("Fax senden", "Send fax"), Senden);
            zu = Knopf(Sprache.T("Abbrechen", "Cancel"), Close);
            Knoepfe.Controls.Add(senden);
            Knoepfe.Controls.Add(zu);
            Knoepfe.Controls.Add(Knopf(Sprache.T("Einstellungen …", "Settings …"), Programm.EinstellungenZeigen));
            Breit(Knoepfe);
            AcceptButton = senden;
            CancelButton = zu;
            an.TextChanged += (s, e) => Pruefen();
            von.SelectedIndexChanged += (s, e) => Pruefen();
            Load += (s, e) => { an.Select(); Laden(); };
            Activated += (s, e) => { if (von.Items.Count == 0) Laden(); };   // Zugang inzwischen eingetragen
            FormClosed += (s, e) => { if (vorschau != null) try { File.Delete(vorschau); } catch (IOException) { } catch (UnauthorizedAccessException) { } };
            Pruefen();
        }

        void Pruefen()
        {
            senden.Enabled = !laeuft && !fertig && Api.Ziel(an.Text) != null && von.SelectedItem != null;
            an.Enabled = von.Enabled = !laeuft && !fertig;
            an.ForeColor = an.Text == "" || Api.Ziel(an.Text) != null ? SystemColors.WindowText : Color.Firebrick;
        }

        async void Laden()
        {
            if (laedt || laeuft || fertig) return;
            if (!Einstellung.Da) { Melden(Sprache.T("Der Zugang zu Telrise fehlt noch. Trage ihn unter „Einstellungen“ ein, dieses Fenster bleibt solange offen.", "Access to Telrise is not set up yet. Enter it under “Settings”, this window stays open meanwhile."), true); return; }
            laedt = true;
            try
            {
                var l = await new Api(Einstellung.Lesen("adresse"), Einstellung.Schluessel).AbsenderHolen();
                if (IsDisposed) return;
                von.Items.Clear();
                von.Items.AddRange(l.ToArray());
                var zuletzt = Einstellung.Lesen("absender");
                if (l.Count > 0) von.SelectedItem = l.FirstOrDefault(x => x.Nummer == zuletzt) ?? l[0];
                Melden(l.Count > 0 ? "" : Sprache.T("Dir ist in Telrise keine Nummer zum Faxen zugeordnet.", "No number for faxing is assigned to you in Telrise."), true);
            }
            catch (Hinweis e) { if (!IsDisposed) Melden(e.Message, true); }
            finally { laedt = false; if (!IsDisposed) Pruefen(); }
        }

        async void Senden()
        {
            var ziel = Api.Ziel(an.Text);
            var a = von.SelectedItem as Absender;
            if (laeuft || fertig || ziel == null || a == null) return;
            laeuft = true;
            zu.Text = Sprache.T("Schließen", "Close");
            Pruefen();
            Melden(Sprache.T("Fax wird übergeben …", "Handing over the fax …"), false);
            string text;
            var fehler = true;
            try
            {
                Einstellung.Schreiben("absender", a.Nummer);
                var api = new Api(Einstellung.Lesen("adresse"), Einstellung.Schluessel);
                var j = await api.Senden(pdf, ziel, a, titel);
                if (!IsDisposed) Melden(string.Format(Sprache.T("Fax an {0} wird gesendet …", "Sending fax to {0} …"), ziel), false);
                var e = await api.Warten(j.Id);
                if (e == null) { fertig = true; text = Sprache.T("Noch kein Ergebnis, bitte in Telrise nachsehen.", "No result yet, please check in Telrise."); }
                else if (e.Status == "sent") { fertig = true; fehler = false; text = string.Format(Sprache.T("Fax an {0} gesendet.", "Fax to {0} sent."), ziel); }
                else text = string.Format(Sprache.T("Fax an {0} nicht gesendet: ", "Fax to {0} not sent: "), ziel) + e.Fehler;
            }
            catch (Hinweis e) { text = e.Message; }
            laeuft = false;
            if (IsDisposed) Programm.Blase(text, fehler);       // Fenster schon geschlossen
            else { Melden(text, fehler); Pruefen(); }
        }

        void Ansehen()
        {
            try
            {
                if (vorschau == null)
                {
                    vorschau = Path.Combine(Path.GetTempPath(), "Telrise-Fax-" + Guid.NewGuid().ToString("N") + ".pdf");
                    File.WriteAllBytes(vorschau, pdf);
                }
                Process.Start(vorschau);
            }
            catch (Exception e) { Melden(e.Message, true); }
        }
    }

    class Einstellungsfenster : Grundfenster
    {
        readonly TextBox adresse = new TextBox { Width = 340 }, schluessel = new TextBox { Width = 340, UseSystemPasswordChar = true };
        readonly Button sichern;

        public Einstellungsfenster() : base(Sprache.T("Telrise Fax – Einstellungen", "Telrise Fax – Settings"))
        {
            adresse.Text = Einstellung.Lesen("adresse");
            schluessel.Text = Einstellung.Schluessel;
            Zeile(Sprache.T("Adresse", "Address"), adresse);
            Zeile(Sprache.T("Schlüssel", "Key"), schluessel);
            Breit(new Label
            {
                AutoSize = true, MaximumSize = new Size(430, 0), ForeColor = SystemColors.GrayText,
                Text = Sprache.T("Den Schlüssel erzeugst Du in Telrise auf Deiner Benutzerseite, Karte „Fax-API“. Füge ihn hier ganz ein, die Adresse trägt sich dann selbst ein.\n\nZum Faxen in jedem Programm drucken und den Drucker „Telrise Fax“ wählen.",
                    "Create the key in Telrise on your user page, card “Fax API”. Paste all of it here, the address is then filled in automatically.\n\nTo fax, print from any program and choose the printer “Telrise Fax”.")
            });
            Breit(Stand);
            schluessel.TextChanged += (s, e) => { string a, k; if (Api.Teilen(schluessel.Text, out a, out k)) { adresse.Text = a; schluessel.Text = k; } };
            sichern = Knopf(Sprache.T("Speichern und prüfen", "Save and test"), Sichern);
            var zu = Knopf(Sprache.T("Schließen", "Close"), Close);
            Knoepfe.Controls.Add(sichern);
            Knoepfe.Controls.Add(zu);
            Breit(Knoepfe);
            AcceptButton = sichern;
            CancelButton = zu;
        }

        async void Sichern()
        {
            sichern.Enabled = false;
            Melden("", false);
            try
            {
                Einstellung.Schreiben("adresse", adresse.Text.Trim());
                Einstellung.Schluessel = schluessel.Text.Trim();
                List<Absender> l = await new Api(adresse.Text, schluessel.Text.Trim()).AbsenderHolen();
                if (IsDisposed) return;
                if (l.Count == 0) Melden(Sprache.T("Verbunden, aber Dir ist keine Nummer zum Faxen zugeordnet.", "Connected, but no number for faxing is assigned to you."), true);
                else Melden(Sprache.T("Verbunden: ", "Connected: ") + string.Join(", ", l.Select(x => x.Name == "" ? x.Nummer : x.Name)), false);
            }
            catch (Hinweis e) { if (!IsDisposed) Melden(e.Message, true); }
            finally { if (!IsDisposed) sichern.Enabled = true; }
        }
    }
}
