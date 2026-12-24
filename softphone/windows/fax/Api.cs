// Api.cs – Fax-API von Telrise (docs/fax-api.md) und die Einstellungen (HKCU\Software\Telrise Fax, Schlüssel per DPAPI).
// Gebaut mit dem csc.exe aus Windows, deshalb C# 5.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace Telrise.Fax
{
    class Hinweis : Exception { public Hinweis(string t) : base(t) { } }

    static class Sprache
    {
        static readonly bool Deutsch = CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "de";
        public static string T(string deutsch, string englisch) { return Deutsch ? deutsch : englisch; }
    }

    class Absender
    {
        public string Nummer, Name, Rufnummer;
        public override string ToString() { return (Name == "" ? Nummer : Name) + " (" + Rufnummer + ")"; }
    }

    class Auftrag { public string Id, Status, Fehler; }

    static class Einstellung
    {
        const string Ort = @"Software\Telrise Fax";
        public static string Lesen(string name)
        {
            using (var k = Registry.CurrentUser.OpenSubKey(Ort)) return k == null ? "" : (k.GetValue(name) as string) ?? "";
        }
        public static void Schreiben(string name, string wert)
        {
            using (var k = Registry.CurrentUser.CreateSubKey(Ort)) k.SetValue(name, wert);
        }
        public static string Schluessel
        {
            get
            {
                using (var k = Registry.CurrentUser.OpenSubKey(Ort))
                {
                    var g = k == null ? null : k.GetValue("schluessel") as byte[];
                    if (g == null) return "";
                    try { return Encoding.UTF8.GetString(ProtectedData.Unprotect(g, null, DataProtectionScope.CurrentUser)); }
                    catch (CryptographicException) { return ""; }
                }
            }
            set
            {
                using (var k = Registry.CurrentUser.CreateSubKey(Ort))
                    if (value == "") k.DeleteValue("schluessel", false);
                    else k.SetValue("schluessel", ProtectedData.Protect(Encoding.UTF8.GetBytes(value), null, DataProtectionScope.CurrentUser), RegistryValueKind.Binary);
            }
        }
        public static bool Da { get { return Lesen("adresse") != "" && Schluessel != ""; } }
    }

    class Api
    {
        readonly string adresse, schluessel;

        public Api(string adresse, string schluessel)
        {
            Uri u;
            adresse = adresse.Trim().TrimEnd('/');
            // http nur zum eigenen Rechner (Tests)
            if (!Uri.TryCreate(adresse, UriKind.Absolute, out u) || !(u.Scheme == "https" || u.Scheme == "http" && u.Host == "127.0.0.1"))
                throw new Hinweis(Sprache.T("Die Adresse der Telefonanlage fehlt oder beginnt nicht mit https://.", "The address of the phone system is missing or does not start with https://."));
            if (schluessel == "") throw new Hinweis(Sprache.T("Es ist noch kein Schlüssel eingetragen.", "No key has been entered yet."));
            this.adresse = adresse;
            this.schluessel = schluessel;
        }

        /// <summary>Telrise zeigt Adresse und Schlüssel zusammen an: https://…#tfax_…</summary>
        public static bool Teilen(string t, out string adresse, out string schluessel)
        {
            var s = t.Trim().Split('#');
            var ok = s.Length == 2 && s[0].StartsWith("http") && s[1] != "";
            adresse = ok ? s[0] : "";
            schluessel = ok ? s[1] : "";
            return ok;
        }

        /// <summary>null = keine gültige Zielnummer</summary>
        public static string Ziel(string t)
        {
            var z = Regex.Replace(t, "[ /()\\-\u00a0]", "");
            return Regex.IsMatch(z, @"^\+?[0-9]{3,24}\z") && z != "110" && z != "112" ? z : null;
        }

        async Task<Dictionary<string, object>> Rufen(string pfad, HttpContent inhalt)
        {
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            // keine Umleitung: Der Schlüssel geht nur an die eingetragene Anlage
            using (var h = new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false })
            using (var c = new HttpClient(h) { Timeout = TimeSpan.FromSeconds(inhalt == null ? 15 : 180) })
            {
                c.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", schluessel);
                c.DefaultRequestHeaders.ExpectContinue = false;
                var url = adresse + "/client/v1/fax/" + pfad;
                HttpResponseMessage r;
                string text;
                try
                {
                    r = inhalt == null ? await c.GetAsync(url) : await c.PostAsync(url, inhalt);
                    text = await r.Content.ReadAsStringAsync();
                }
                catch (Exception e)
                {
                    if (!(e is HttpRequestException || e is TaskCanceledException || e is IOException)) throw;
                    // Nicht von selbst wiederholen: Das Fax ist vielleicht schon unterwegs
                    var w = e.GetBaseException() as WebException;
                    var nieDa = w != null && (w.Status == WebExceptionStatus.NameResolutionFailure || w.Status == WebExceptionStatus.ConnectFailure || w.Status == WebExceptionStatus.TrustFailure);
                    if (inhalt != null && !nieDa) throw new Hinweis(Sprache.T("Keine Antwort von Telrise. Das Fax ist vielleicht trotzdem unterwegs, bitte dort unter „Fax“ nachsehen.", "No answer from Telrise. The fax may still be on its way, please check there under “Fax”."));
                    throw new Hinweis(Sprache.T("Telrise ist nicht erreichbar: ", "Telrise cannot be reached: ") + e.GetBaseException().Message);
                }
                using (r)
                {
                    var code = (int)r.StatusCode;
                    if (code == 401) throw new Hinweis(Sprache.T("Telrise lehnt den Schlüssel ab.", "Telrise rejects the key."));
                    Dictionary<string, object> j = null;
                    try { j = new JavaScriptSerializer().DeserializeObject(text) as Dictionary<string, object>; } catch (ArgumentException) { } catch (InvalidOperationException) { }
                    if (code == 200 && j != null && true.Equals(Wert(j, "ok"))) return j;
                    var f = j == null ? null : Wert(j, "error") as string;
                    throw new Hinweis(f ?? string.Format(Sprache.T("Telrise meldet Fehler {0}. Ist dort die Fax-API vorhanden?", "Telrise reports error {0}. Does it have the fax API?"), code));
                }
            }
        }
        static object Wert(Dictionary<string, object> d, string n) { object w; return d.TryGetValue(n, out w) ? w : null; }
        static string Text(Dictionary<string, object> d, string n) { return Convert.ToString(Wert(d, n), CultureInfo.InvariantCulture) ?? ""; }
        static Auftrag AlsAuftrag(Dictionary<string, object> j)
        {
            var a = Wert(j, "job") as Dictionary<string, object>;
            if (a == null) throw new Hinweis(Sprache.T("Unerwartete Antwort von Telrise.", "Unexpected answer from Telrise."));
            return new Auftrag { Id = Text(a, "id"), Status = Text(a, "status"), Fehler = Text(a, "error") };
        }

        public async Task<List<Absender>> AbsenderHolen()
        {
            var l = new List<Absender>();
            foreach (var x in (Wert(await Rufen("senders", null), "senders") as object[]) ?? new object[0])
            {
                var a = x as Dictionary<string, object>;
                if (a != null) l.Add(new Absender { Nummer = Text(a, "number"), Name = Text(a, "name"), Rufnummer = Text(a, "caller_id") });
            }
            return l;
        }

        public async Task<Auftrag> Senden(byte[] pdf, string an, Absender von, string titel)
        {
            using (var f = new MultipartFormDataContent())
            {
                foreach (var p in new[] { new[] { "to", an }, new[] { "from", von.Nummer }, new[] { "header", von.Name.Length > 50 ? von.Name.Substring(0, 50) : von.Name } })
                {
                    var t = new ByteArrayContent(Encoding.UTF8.GetBytes(p[1]));
                    t.Headers.TryAddWithoutValidation("Content-Disposition", "form-data; name=\"" + p[0] + "\"");
                    f.Add(t);
                }
                var d = new ByteArrayContent(pdf);
                // Kopfzeilen nimmt .NET nur in Latin-1: UTF-8-Bytes einzeln als Zeichen
                var name = Encoding.GetEncoding(28591).GetString(Encoding.UTF8.GetBytes(Regex.Replace(titel, "[\\p{C}\"\\\\/]", "_") + ".pdf"));
                d.Headers.TryAddWithoutValidation("Content-Disposition", "form-data; name=\"file\"; filename=\"" + name + "\"");
                d.Headers.ContentType = new MediaTypeHeaderValue("application/pdf");
                f.Add(d);
                return AlsAuftrag(await Rufen("send", f));
            }
        }

        /// <summary>Wartet auf das Ergebnis; null = nach 20 Minuten noch keins</summary>
        public async Task<Auftrag> Warten(string id)
        {
            for (var ende = DateTime.UtcNow.AddMinutes(20); DateTime.UtcNow < ende;)
            {
                await Task.Delay(4000);
                try { var a = AlsAuftrag(await Rufen("jobs/" + id, null)); if (a.Status != "sending") return a; } catch (Hinweis) { }
            }
            return null;
        }
    }
}
