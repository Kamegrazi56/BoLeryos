import { useEffect, useState } from "react";
import { inputStyle } from "./data/gameData";

// Une unité vaut un millionième. Convertir avant de sommer évite un appareil en trop.
export function unitesFret(saisie) {
  if (!saisie) return 0;
  if (!/^(?:\d+(?:[.,]\d{0,6})?|[.,]\d{1,6})$/.test(saisie)) return NaN;
  const [entier, fraction = ""] = saisie.split(/[.,]/);
  const nombre = Number(entier + fraction.padEnd(6, "0"));
  return Number.isSafeInteger(nombre) ? nombre : NaN;
}

function saisieMillions(unites) {
  return (Number(unites) / 1_000_000).toLocaleString("fr-FR", {
    useGrouping: false, maximumFractionDigits: 6,
  });
}

export function afficherMillions(unites) {
  // Le taux du pilier peut donner des quarts d’unité.
  return (unites / 1_000_000).toLocaleString("fr-FR", { maximumFractionDigits: 8 }) + " M";
}

export function ChampMillions({ nom, valeur, modifier, disabled, positif = false }) {
  const quantite = unitesFret(valeur);
  const invalide = !Number.isFinite(quantite) || (positif && valeur !== "" && quantite === 0);
  return <label className="text-xs block mb-1">{nom} (millions)
    <input type="text" inputMode="decimal" value={valeur} disabled={disabled}
      aria-invalid={invalide} onChange={event => modifier(event.target.value)}
      className="block w-full px-3 py-2 rounded-lg text-sm" style={inputStyle} />
    {invalide && <span role="alert">Saisis un nombre {positif ? "supérieur à zéro" : "positif ou nul"} avec 6 décimales maximum.</span>}
  </label>;
}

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
      setValeur(sauvegarde ? saisieMillions(sauvegarde) : "");
    } catch {
      setMessage("Lecture du fret enregistré impossible dans ce navigateur.");
    }
  }, [cle, instance]);

  function enregistrer(fret) {
    if (!Number.isSafeInteger(Number(fret)) || Number(fret) <= 0) {
      setMessage("Saisis un fret valide en millions.");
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
      setValeur(saisieMillions(data.fret));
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
    <div className="max-w-xs">
      <ChampMillions nom={"Fret unitaire du " + nom} valeur={fret.valeur} positif
        disabled={fret.lecture || !fret.instance}
        modifier={valeur => {
          fret.setValeur(valeur);
          fret.setMessage("");
          onChange?.();
        }} />
    </div>
    <p className="text-xs mt-3">1,5 M correspond à 1 500 000 unités.</p>
    <div className="flex flex-wrap gap-3 mt-4">
      <button type="button" disabled={fret.lecture || !fret.instance} onClick={() => fret.scanner(onChange)}
        className="rounded-lg px-4 py-2 text-sm font-medium" style={{ background:"var(--accent)", color:"var(--on-accent)" }}>
        {fret.lecture ? "Scan en cours…" : "Scanner et enregistrer"}
      </button>
      <button type="button" disabled={fret.lecture || !fret.instance || !fret.valeur}
        onClick={() => fret.enregistrer(unitesFret(fret.valeur))} className="rounded-lg px-4 py-2 text-sm" style={inputStyle}>
        Enregistrer la saisie
      </button>
    </div>
    <p className="text-xs mt-3" role="status">{fret.message}</p>
  </div>;
}
