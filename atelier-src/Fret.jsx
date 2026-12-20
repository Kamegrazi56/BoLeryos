import { useEffect, useState } from "react";
import { inputStyle } from "./data/gameData";

export function useFret(appareil) {
  const [instance, setInstance] = useState(() => window.Instance.current());
  const [valeur, setValeur] = useState("");
  const [message, setMessage] = useState("");
  const [lecture, setLecture] = useState(false);
  const cle = `fret:${instance}:${appareil}`;

  useEffect(() => {
    const actualiser = () => setInstance(window.Instance.current());
    actualiser();
    window.addEventListener("boleryos:instances", actualiser);
    return () => window.removeEventListener("boleryos:instances", actualiser);
  }, []);

  useEffect(() => {
    if (!instance) return;
    try {
      const sauvegarde = localStorage.getItem(cle);
      setValeur(sauvegarde || "");
    } catch {
      setMessage("Lecture du fret enregistré impossible dans ce navigateur.");
    }
  }, [cle, instance]);

  function enregistrer(fret) {
    if (!Number.isSafeInteger(Number(fret)) || Number(fret) <= 0) {
      setMessage("Saisis un fret entier supérieur à zéro.");
      return;
    }
    try {
      localStorage.setItem(cle, String(fret));
      setMessage("Fret enregistré pour cette instance dans ce navigateur.");
    } catch {
      setMessage("Fret disponible, mais enregistrement impossible dans ce navigateur.");
    }
  }

  async function scanner(onChange) {
    setLecture(true);
    setMessage("Lecture des appareils spécialisés…");
    try {
      const res = await window.Instance.fetchAs(instance, "/api/tools/freight/" + appareil, { method: "POST" });
      if (res.status === 404) throw new Error("Scan indisponible sur cette instance.");
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Scan impossible.");
      if (!Number.isSafeInteger(data.fret) || data.fret <= 0) throw new Error("Fret illisible.");
      setValeur(String(data.fret));
      onChange?.();
      enregistrer(data.fret);
    } catch (error) {
      setMessage(error instanceof TypeError || error instanceof SyntaxError ? "Scan impossible. Réessaie." : error.message);
    } finally {
      setLecture(false);
    }
  }

  return { valeur, setValeur, message, setMessage, lecture, instance, scanner, enregistrer };
}

export function ChampFret({ fret, nom, onChange }) {
  return <div>
    <label className="text-xs block mb-1">Fret unitaire
      <input type="number" aria-label={"Fret unitaire du " + nom} min="1" value={fret.valeur}
        disabled={fret.lecture || !fret.instance}
        onChange={event => {
          fret.setValeur(event.target.value);
          fret.setMessage("");
          onChange?.();
        }}
        className="block w-full max-w-xs px-3 py-2 rounded-lg text-sm" style={inputStyle} />
    </label>
    <div className="flex flex-wrap gap-3 mt-4">
      <button type="button" disabled={fret.lecture || !fret.instance} onClick={() => fret.scanner(onChange)}
        className="rounded-lg px-4 py-2 text-sm font-medium" style={{ background:"var(--accent)", color:"var(--on-accent)" }}>
        {fret.lecture ? "Scan en cours…" : "Scanner et enregistrer"}
      </button>
      <button type="button" disabled={fret.lecture || !fret.instance || !fret.valeur}
        onClick={() => fret.enregistrer(fret.valeur)} className="rounded-lg px-4 py-2 text-sm" style={inputStyle}>
        Enregistrer la saisie
      </button>
    </div>
    <p className="text-xs mt-3" role="status">{fret.message}</p>
  </div>;
}
