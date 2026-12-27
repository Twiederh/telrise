// Moderatoren.cs – Fenster „Moderatoren des Webinars“: Wer von den Eingeladenen moderiert mit? telrise schickt jedem seinen eigenen Link
// per Mail; der Termin bleibt für alle gleich (Link für Teilnehmer).
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;

namespace Telrise.Outlook
{
    static class Moderatoren
    {
        class Zeile { public Moderator M; public override string ToString() { return M.Name == "" || M.Name == M.Mail ? M.Mail : M.Name + " (" + M.Mail + ")"; } }

        static bool Gleich(string a, string b) { return string.Equals(a, b, StringComparison.OrdinalIgnoreCase); }

        public static void Zeigen(string id, List<Moderator> stand, List<Moderator> eingeladene)
        {
            var ich = stand.FirstOrDefault(m => m.Ich) ?? new Moderator();
            var co = stand.Where(m => !m.Ich).ToList();
            var alle = new List<Moderator>(co);
            foreach (var p in eingeladene)
                if (!Gleich(p.Mail, ich.Mail) && !alle.Any(a => Gleich(a.Mail, p.Mail))) alle.Add(p);

            using (var f = new Form
            {
                Text = "Moderatoren des Webinars", Font = SystemFonts.MessageBoxFont, AutoScaleMode = AutoScaleMode.Font, StartPosition = FormStartPosition.CenterScreen,
                FormBorderStyle = FormBorderStyle.Sizable, MinimizeBox = false, MaximizeBox = false, ShowInTaskbar = false, ClientSize = new Size(460, 380), MinimumSize = new Size(380, 320), Padding = new Padding(12)
            })
            {
                var oben = new Label
                {
                    Dock = DockStyle.Top, AutoSize = true, MaximumSize = new Size(430, 0), Padding = new Padding(0, 0, 0, 10),
                    Text = "Sie moderieren, alle Eingeladenen sind Teilnehmer. "
                        + (ich.Mail != "" && ich.Stand != "fehler" ? "Ihr eigener Link kommt per E-Mail an " + ich.Mail + "." : "Ihr eigener Link ließ sich nicht per E-Mail schicken, bitte kopieren Sie ihn hier.")
                        + "\n\n" + (alle.Count > 0 ? "Wer moderiert mit? Co-Moderatoren bekommen ihren eigenen Link per E-Mail."
                            : "Co-Moderatoren: erst Personen zum Termin einladen, dann „Konferenz“ → „Moderatoren des Webinars“ öffnen.")
                };
                var liste = new CheckedListBox { Dock = DockStyle.Fill, CheckOnClick = true, IntegralHeight = false, Enabled = alle.Count > 0, AccessibleName = "Co-Moderatoren" };
                foreach (var p in alle) liste.Items.Add(new Zeile { M = p }, co.Contains(p));
                var unten = new FlowLayoutPanel { Dock = DockStyle.Bottom, AutoSize = true, FlowDirection = FlowDirection.RightToLeft, Padding = new Padding(0, 10, 0, 0) };
                var weg = new Button { Text = "Schließen", AutoSize = true, DialogResult = DialogResult.Cancel };
                var gut = new Button { Text = "Übernehmen", AutoSize = true, Enabled = alle.Count > 0 };
                var link = new Button { Text = "Meinen Link kopieren", AutoSize = true, Enabled = ich.Link != "" };
                link.Click += (s, e) => { try { Clipboard.SetText(ich.Link); link.Text = "Kopiert"; } catch (System.Runtime.InteropServices.ExternalException) { } };
                gut.Click += (s, e) =>
                {
                    try
                    {
                        f.UseWaitCursor = true;
                        gut.Enabled = false;
                        var neu = Anlage.ModeratorenSetzen(id, liste.CheckedItems.Cast<Zeile>().Select(z => z.M));
                        if (neu.Any(m => !m.Ich && m.Stand == "fehler"))
                            MessageBox.Show(f, "Übernommen, aber nicht jede E-Mail ging hinaus. Die Links stehen in Telrise unter „Konferenz reservieren“.", "Telrise", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        f.Close();
                    }
                    catch (Exception x)
                    {
                        MessageBox.Show(f, Anlage.Text(x), "Telrise", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    }
                    finally { f.UseWaitCursor = false; gut.Enabled = true; }
                };
                unten.Controls.AddRange(new Control[] { weg, gut, link });
                f.Controls.Add(liste);               // Fill zuerst, sonst liegt es unter den Rändern
                f.Controls.Add(oben);
                f.Controls.Add(unten);
                f.CancelButton = weg;
                f.ShowDialog();
            }
        }
    }
}
