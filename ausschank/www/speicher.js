// Verbindet die Oberfläche mit dem Speicher der App (server.py)
{
  const hoerer = {};
  let gesehen = 0, geschrieben = 0, laeuft = false;
  const hole = async (url, body) => {
    const r = await fetch(url, {
      signal: AbortSignal.timeout(8000), cache: 'no-store',
      ...(body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}),
    });
    if (!r.ok) throw {code: r.status === 400 ? 'invalid_argument' : 'unavailable'};
    return r.json();
  };
  const schreib = async (pfad, inhalt) => {
    const {rev} = await hole('api/stand', {pfad, inhalt});
    geschrieben = Math.max(geschrieben, rev);
  };
  const frag = async () => {
    if (laeuft) return;
    laeuft = true;
    try {
      const d = await hole('api/stand?seit=' + gesehen);
      // Ältere Antwort als die letzte eigene Buchung: verwerfen, sonst ginge ein Strich verloren
      if (d.rev >= geschrieben) {
        gesehen = d.rev;
        for (const [s, inhalt] of Object.entries(d.neu))
          hoerer[s]?.({metadata: {fromCache: false}, docs: Object.entries(inhalt).map(([id, b]) => ({id, data: () => b}))});
      }
    } catch {} finally { laeuft = false; }
  };
  const db = {
    doc: pfad => ({set: b => schreib(pfad, b), delete: () => schreib(pfad, null)}),
    collection: name => ({
      orderBy() { return this; }, limit() { return this; },
      onSnapshot(f) { hoerer[name] = f; if (Object.keys(hoerer).length === 3) { frag(); setInterval(frag, 3000); } },
    }),
  };
  const downloads = {
    async save({filename, data}) {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([data], {type: 'text/csv'}));
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    },
  };
  window.claude = {use: async n => ({db, downloads})[n] ?? null};
}
