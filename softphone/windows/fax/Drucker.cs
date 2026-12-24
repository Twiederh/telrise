// Drucker.cs – Drucker „Telrise Fax“: Der in Windows enthaltene Treiber „Microsoft Print To PDF“ schickt das PDF an einen
// TCP-Anschluss auf 127.0.0.1, dort nimmt es dieses Programm an. Kein eigener Treiber.
// Anlegen und Entfernen ruft das MSI mit Systemrechten auf (--drucker-an, --drucker-aus).
using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;

namespace Telrise.Fax
{
    static class Drucker
    {
        public const string Name = "Telrise Fax";
        public const int Port = 19104;
        const int Hoechstens = 50 * 1024 * 1024;

        const string An = @"$ErrorActionPreference='Stop'; $n='Telrise Fax'; $d='Microsoft Print To PDF'
if (-not (Get-PrinterDriver -Name $d -EA 0)) { Add-PrinterDriver -Name $d }
if (-not (Get-PrinterPort -Name $n -EA 0)) { Add-PrinterPort -Name $n -PrinterHostAddress 127.0.0.1 -PortNumber 19104 }
$p = Get-Printer -Name $n -EA 0
if ($p) { Set-Printer -Name $n -DriverName $d -PortName $n } else { Add-Printer -Name $n -DriverName $d -PortName $n }";
        // nur der eigene Drucker am eigenen Anschluss
        const string Aus = @"$n='Telrise Fax'; $p = Get-Printer -Name $n -EA 0
if ($p -and $p.PortName -eq $n) { Get-PrintJob -PrinterName $n -EA 0 | Remove-PrintJob -EA 0; Remove-Printer -Name $n }
for ($i = 0; $i -lt 10 -and (Get-PrinterPort -Name $n -EA 0); $i++) { Remove-PrinterPort -Name $n -EA 0; Start-Sleep -Milliseconds 500 }";

        public static int Einrichten(bool an)
        {
            var b = Convert.ToBase64String(Encoding.Unicode.GetBytes("$ProgressPreference='SilentlyContinue'; try { " + (an ? An : Aus) + "\nexit 0 } catch { exit 1 }"));
            var pfad = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), @"WindowsPowerShell\v1.0\powershell.exe");
            using (var p = Process.Start(new ProcessStartInfo(pfad, "-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + b) { UseShellExecute = false, CreateNoWindow = true }))
            {
                if (!p.WaitForExit(90000)) { p.Kill(); return 2; }
                return p.ExitCode;
            }
        }

        /// <summary>Nimmt Druckaufträge an; angekommen läuft in einem Hintergrundfaden.</summary>
        public static void Lauschen(Action<byte[]> angekommen, Action zuGross)
        {
            new Thread(() =>
            {
                while (true)
                {
                    var l = new TcpListener(IPAddress.Loopback, Port);   // aus dem Netz nicht erreichbar
                    try
                    {
                        l.ExclusiveAddressUse = true;
                        l.Start();
                        while (true)
                        {
                            var c = l.AcceptTcpClient();
                            ThreadPool.QueueUserWorkItem(x => Annehmen(c, angekommen, zuGross));
                        }
                    }
                    catch (SocketException) { }     // belegt, z. B. von einem zweiten angemeldeten Benutzer
                    finally { l.Stop(); }
                    Thread.Sleep(5000);
                }
            }) { IsBackground = true }.Start();
        }

        static void Annehmen(TcpClient c, Action<byte[]> angekommen, Action zuGross)
        {
            using (c)
            using (var m = new MemoryStream())
            {
                try
                {
                    c.ReceiveTimeout = 120000;
                    var s = c.GetStream();
                    var b = new byte[65536];
                    int n;
                    while ((n = s.Read(b, 0, b.Length)) > 0)
                    {
                        m.Write(b, 0, n);
                        if (m.Length > Hoechstens) { zuGross(); return; }
                    }
                }
                catch (IOException) { return; }     // abgebrochener Druck
                if (m.Length > 0) angekommen(m.ToArray());
            }
        }

        public static bool IstPdf(byte[] d)
        {
            return d.Length > 100 && Encoding.ASCII.GetString(d, 0, 5) == "%PDF-" && Encoding.ASCII.GetString(d, d.Length - 64, 64).Contains("%%EOF");
        }

        /// <summary>Titel aus dem PDF, sonst „Dokument“</summary>
        public static string Titel(byte[] d)
        {
            var ersatz = Sprache.T("Dokument", "Document");
            var latin = Encoding.GetEncoding(28591);
            var t = Regex.Match(latin.GetString(d), @"/Title\s*\(((?:\\.|[^\\)])*)\)", RegexOptions.Singleline | RegexOptions.RightToLeft);
            if (!t.Success) return ersatz;
            var roh = Regex.Replace(t.Groups[1].Value, @"\\([0-7]{1,3}|\r\n|.)", x =>
            {
                var z = x.Groups[1].Value;
                if (z[0] >= '0' && z[0] <= '7') return ((char)(Convert.ToInt32(z, 8) & 255)).ToString();
                return z == "n" ? "\n" : z == "r" ? "\r" : z == "t" ? "\t" : z == "b" ? "\b" : z == "f" ? "\f" : z[0] == '\r' || z[0] == '\n' ? "" : z;
            }, RegexOptions.Singleline);
            if (roh.StartsWith("\u00fe\u00ff")) roh = Encoding.BigEndianUnicode.GetString(latin.GetBytes(roh.Substring(2)));
            roh = Regex.Replace(roh, @"\p{C}+", " ").Trim();
            if (roh.Length > 80) roh = roh.Substring(0, 80);
            return roh == "" || roh == "document" ? ersatz : roh;
        }
    }
}
