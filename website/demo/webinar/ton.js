// AudioWorklets der Webinar-Seite: Umrechnen zwischen der Rate des Geräts und PCM 16 kHz (16 bit mono) der Videobrücke.
class Aufnahme extends AudioWorkletProcessor {
  constructor() { super(); this.schritt = sampleRate / 16000; this.rest = 0; this.summe = 0; this.zahl = 0; this.aus = new Int16Array(320); this.n = 0; }
  process([ein]) {
    const k = ein[0];
    if (!k) return true;
    for (const x of k) {
      this.summe += x; this.zahl++; this.rest++;
      while (this.rest >= this.schritt) {                    // Mittel über die Werte eines Ausgabewerts = einfacher Tiefpass
        this.rest -= this.schritt;
        const v = this.zahl ? this.summe / this.zahl : x;
        if (this.rest < 1) { this.summe = 0; this.zahl = 0; }
        this.aus[this.n++] = Math.max(-1, Math.min(1, v)) * 32767;
        if (this.n === 320) { this.port.postMessage(this.aus.buffer, [this.aus.buffer]); this.aus = new Int16Array(320); this.n = 0; }
      }
    }
    return true;
  }
}

class Wiedergabe extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ring = new Float32Array(16000); this.lesen = 0; this.voll = 0; this.bruch = 0; this.laeuft = false; this.takt = 0;
    this.port.onmessage = (e) => {
      const d = new Int16Array(e.data);
      for (const x of d) {
        this.ring[(this.lesen + this.voll) % 16000] = x / 32768;
        if (this.voll < 16000) this.voll++; else this.lesen = (this.lesen + 1) % 16000;
      }
      if (this.voll > 9600) { const weg = this.voll - 2400; this.lesen = (this.lesen + weg) % 16000; this.voll -= weg; }  // > 600 ms: aufholen
    };
  }
  process(_e, [aus]) {
    const k = aus[0], schritt = 16000 / sampleRate;
    if (!this.laeuft && this.voll >= 1920) this.laeuft = true;      // 120 ms Vorrat gegen Schwankungen im Netz
    for (let i = 0; i < k.length; i++) {
      if (!this.laeuft || this.voll < 2) { this.laeuft = false; k[i] = 0; continue; }
      const a = this.ring[this.lesen], b = this.ring[(this.lesen + 1) % 16000];
      k[i] = a + (b - a) * this.bruch;
      this.bruch += schritt;
      while (this.bruch >= 1) { this.bruch -= 1; this.lesen = (this.lesen + 1) % 16000; this.voll--; }
    }
    // Takt für die Kamera: Zeitgeber der Seite bremst der Browser im Hintergrund, den Ton nicht
    this.takt += k.length;
    if (this.takt >= sampleRate / 15) { this.takt -= sampleRate / 15; this.port.postMessage(0); }
    return true;
  }
}
registerProcessor("aufnahme", Aufnahme);
registerProcessor("wiedergabe", Wiedergabe);
