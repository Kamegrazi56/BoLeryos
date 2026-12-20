import { useEffect, useState } from "react";

const ressources = ["fer", "cristal", "ether"];
const noms = ["Fer", "Cristal", "Éther"];
const fmt = n => n.toLocaleString("fr-FR");

function mouvements(quantites, offres, index) {
  return quantites.flatMap((ligne, j) => ligne[index]
    ? [fmt(ligne[index]) + " × " + offres[j].hours + " h"]
    : []).join(", ") || "Aucun";
}

export default function PlanCoffres({objectifs, stocks, capacites, inventaire, echos, quotas, types, base}) {
  const cible = objectifs.map(Number);
  const offres = types.map(t => ({
    hours: t.multiplier, cost: t.echo,
    gains: t.gains ?? ressources.map(r => Number(base[r]) * t.multiplier),
    usable: Math.min(Number(inventaire[t.key]), quotas[t.multiplier] ?? Infinity),
  }));
  const body = cible.some(Boolean) ? JSON.stringify({
    resources: cible, stocks: stocks.map(Number), capacities: capacites ?? cible,
    echoes: Number(echos), offers: offres,
  }) : "";
  const [reponse, setReponse] = useState(null);
  useEffect(() => {
    if (!body) return;
    const controller = new AbortController();
    const attente = setTimeout(async () => {
      try {
        const res = await fetch("/api/tools/chests/workshop/plan", {
          method: "POST", headers: {"Content-Type": "application/json"}, body, signal: controller.signal,
        });
        const plan = await res.json();
        if (!res.ok) throw Error(typeof plan.detail === "string" ? plan.detail : "Vérifie les quantités saisies.");
        if (!controller.signal.aborted) setReponse({body, plan});
      } catch (err) {
        if (!controller.signal.aborted) setReponse({body, erreur: err.message});
      }
    }, 250);
    return () => { clearTimeout(attente); controller.abort(); };
  }, [body]);

  if (!body) return <p>Renseigne au moins une ressource souhaitée pour voir le plan.</p>;
  if (reponse?.body !== body) return <p role="status">Calcul du plan…</p>;
  if (reponse.erreur) return <p role="status">{reponse.erreur}</p>;
  const {plan} = reponse;
  return <div>
    <p role="status">{plan.possible ? "Objectif atteignable." : "Objectif insuffisamment couvert."}
      {" "}Dépense prévue : {fmt(plan.cost)} Échos. Solde restant : {fmt(plan.echoes - plan.cost)}.
      {plan.additional > 0 && " Échos supplémentaires nécessaires : " + fmt(plan.additional) + "."}
    </p>
    {cible.map((n, i) => n > 0 && <section key={i} className="rounded-xl p-4 mt-2" style={{background:"var(--bg-surface)"}}>
      <h3>{noms[i]}</h3>
      <p>Objectif : {fmt(n)} · Pris à quai : {fmt(Math.min(n, plan.stocks[i]))}</p>
      <p>Coffres possédés à utiliser : {mouvements(plan.uses, offres, i)}</p>
      <p>Achats : {mouvements(plan.buys, offres, i)} · {fmt(plan.buys.reduce((s, row, j) => s + row[i] * offres[j].cost, 0))} Échos</p>
      <p>Ressource manquante : {fmt(plan.missing[i])}</p>
    </section>)}
  </div>;
}
