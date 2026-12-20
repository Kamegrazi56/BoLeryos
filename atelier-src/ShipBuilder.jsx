import { useState, useMemo, useEffect, useRef } from "react";
import { Calculator } from "lucide-react";
import { inputStyle, SEED_LIBRARY_FULL } from "./data/gameData";
import PlayerCoordinates from "./PlayerCoordinates";
import PlanCoffres from "./PlanCoffres";
import { useFret, ChampFret } from "./Fret";

// Formate un nombre pour l'affichage avec un séparateur de milliers (espace),
// pour la lecture des grandes valeurs (ressources, volumes, etc.). Ne pas
// utiliser sur la valeur d'un <input> éditable (casserait la saisie).
const fmtNum = (value, decimals = 0) => {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return Number(value).toLocaleString("fr-FR", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
};

// Les 4 durées de coffre de ressources : coût fixe en échos (non lié à la durée,
// donc non calculable) et multiplicateur de durée (appliqué au rendement du
// coffre 1h pour dériver le rendement des autres durées).
const QUOTAS_COFFRES = {6: 20, 24: 5};
const COFFRE_TYPES = [
  { key: "h1", label: "Coffre 1h", echo: 2, multiplier: 1 },
  { key: "h6", label: "Coffre 6h", echo: 8, multiplier: 6 },
  { key: "h12", label: "Coffre 12h", echo: 15, multiplier: 12 },
  { key: "h24", label: "Coffre 24h", echo: 30, multiplier: 24 },
];

// Dictionnaire des explications de ratios : formule + signification, affichées
// au clic sur le libellé du ratio (voir RatioLabel dans le composant).
const RATIO_INFO = {
  coutParPoint: {
    label: "Coût par point",
    formule: "Valeur ressources totale du vaisseau ÷ valeur de la statistique",
    sens: "Plus c'est bas, plus cette statistique est économique à obtenir sur ce design. Chaque ligne applique la formule à une statistique différente (Attaque, Blindage, Bouclier, Survie, Fret) — ce n'est pas une répartition du coût entre les stats, mais 5 mesures indépendantes.",
  },
  ratioFretCout: {
    label: "Ratio fret/coût",
    formule: "Fret ÷ Valeur ressources",
    sens: "Plus c'est haut, plus le vaisseau transporte de fret pour chaque unité de ressource investie.",
  },
  ratioCombat: {
    label: "Ratio combat",
    formule: "(Attaque × Survie) ÷ Valeur ressources",
    sens: "Efficacité de combat globale, en multipliant (pas en additionnant) attaque et survie : un vaisseau sans attaque ou sans survie compte pour zéro, ce qu'une simple somme masquerait. Plus c'est haut, meilleur est le rapport combat/coût.",
  },
  ratioEquilibre: {
    label: "Équilibre",
    formule: "Survie ÷ Attaque",
    sens: "Indique la spécialisation du design, ce n'est pas une valeur à maximiser. Au-dessus de 1 : le vaisseau penche vers la défense. En dessous de 1 : il penche vers l'attaque.",
  },
  valeurRessources: {
    label: "Valeur ressources",
    formule: "Fer × 1 + Cristal × 1,5 + Éther × 3",
    sens: "Coût total pondéré du design (le \"coût pondéré\" utilisé partout dans l'outil). Plus c'est bas, moins le vaisseau coûte cher à produire.",
  },
  degatsParRessource: {
    label: "Dégâts/ress.",
    formule: "Attaque ÷ Valeur ressources",
    sens: "Dégâts infligés par unité de ressource investie. Plus c'est haut, meilleur est le rendement offensif pour le prix.",
  },
  coutParTir: {
    label: "Coût/tir",
    formule: "Valeur ressources ÷ Cadence de tir",
    sens: "Coût pour chaque tir tiré par le vaisseau. Plus c'est bas, meilleur est le rapport coût/volume de tir.",
  },
  pvParRessource: {
    label: "PV/ress.",
    formule: "(Blindage + Bouclier) ÷ Valeur ressources",
    sens: "Points de vie totaux (structure + bouclier) par unité de ressource. Plus c'est haut, plus le vaisseau est résistant pour son prix.",
  },
  ratioBouclierCoque: {
    label: "Bouclier/coque",
    formule: "Bouclier ÷ Blindage",
    sens: "Au-dessus de 1 : configuration invalide, le jeu refuse un bouclier supérieur à la coque (affiché en rouge dans le tableau).",
  },
  vitesseInfo: {
    label: "Vitesse",
    formule: "Vitesse du réacteur choisi × sa quantité",
    sens: "Ce n'est pas un ratio de coût : la vitesse se maximise en choisissant le réacteur selon le volume disponible, pas en l'optimisant contre le coût.",
  },
};

export default function ShipBuilder({ activeTab }) {

  const recyclage = useFret("recycleur-ii");
  const transport = useFret("transporteur-ii");
  const [library] = useState(() => {
    try {
      const items = JSON.parse(localStorage.getItem("ship-library"));
      if (Array.isArray(items) && items.length) return items;
    } catch { /* Utiliser les composants intégrés. */ }
    return SEED_LIBRARY_FULL;
  });

  // Seul le vaisseau d'attaque est proposé désormais (cargo/expédition retirés).
  const shipType = "attaque";

  // --- Concepteur de vaisseau : sous-onglets et optimiseur par caractéristiques ---
  const [conceptionView, setConceptionView] = useState("manuel");
  const [optTargets, setOptTargets] = useState({
    attaqueMin: "",
    blindageMin: "",
    bouclierMin: "",
    fretMin: "",
  });
  const [optFretMode, setOptFretMode] = useState("min");
  const [optFixedInfra, setOptFixedInfra] = useState(false);
  const [optInfraId, setOptInfraId] = useState("");
  const [optReacteurId, setOptReacteurId] = useState("");
  const [optReacteurQty, setOptReacteurQty] = useState(1);

  // --- Concepteur de vaisseau : sous-onglet "Optimisation par budget ressources" ---
  const [budgetTargets, setBudgetTargets] = useState({
    attaqueMin: "",
    blindageMin: "",
    bouclierMin: "",
    fretMin: "",
  });
  const [budgetFretMode, setBudgetFretMode] = useState("min");
  const [budgetMaxFer, setBudgetMaxFer] = useState("");
  const [budgetMaxCristal, setBudgetMaxCristal] = useState("");
  const [budgetMaxEther, setBudgetMaxEther] = useState("");
  const [budgetFixedInfra, setBudgetFixedInfra] = useState(false);
  const [budgetInfraId, setBudgetInfraId] = useState("");
  const [budgetReacteurId, setBudgetReacteurId] = useState("");
  const [budgetReacteurQty, setBudgetReacteurQty] = useState(1);

  // --- Concepteur de vaisseau : sous-onglet "Classement par critère" (Top 10) ---
  const [rankTargets, setRankTargets] = useState({
    attaqueMin: "",
    blindageMin: "",
    bouclierMin: "",
    fretMin: "",
  });
  const [rankFretMode, setRankFretMode] = useState("min");
  const [rankFixedInfra, setRankFixedInfra] = useState(false);
  const [rankInfraId, setRankInfraId] = useState("");
  const [rankReacteurId, setRankReacteurId] = useState("");
  const [rankReacteurQty, setRankReacteurQty] = useState(1);
  const [rankObjective, setRankObjective] = useState("ratioCombat");

  // --- Fret recyclage : nombre de recycleurs nécessaires pour rapatrier un stock ---
  const [recycleFer, setRecycleFer] = useState("");
  const [recycleCristal, setRecycleCristal] = useState("");
  const [recycleEther, setRecycleEther] = useState("");
  const [recycleResult, setRecycleResult] = useState(null);

  // --- Calculateur coffre ressource : seul le coffre 1h se remplit, les autres
  // durées (6h/12h/24h) sont dérivées en multipliant par la durée. ---
  const [coffreValues, setCoffreValues] = useState({ fer: "", cristal: "", ether: "" });
  const [offresCoffres, setOffresCoffres] = useState(null);
  const [quotasOuverture, setQuotasOuverture] = useState(null);
  const [lecture, setLecture] = useState(false);
  const [messageScan, setMessageScan] = useState("");

  async function scannerCoffres() {
    setLecture(true);
    setMessageScan("Lecture de la Fédération et de l’inventaire…");
    try {
      const response = await fetch("/api/tools/chests/workshop", {method: "POST"});
      const data = await response.json();
      if (!response.ok) throw Error(data.detail || "Scan impossible.");
      const [fer, cristal, ether] = data.offers[1].gains;
      setCoffreValues({fer, cristal, ether});
      setOffresCoffres(data.offers);
      setQuotasOuverture(data.limits);
      setCoffreInventaire(data.inventory);
      setCoffreEchosDisponibles(data.echoes);
      try {
        localStorage.setItem("coffre-config", JSON.stringify({h1: {fer, cristal, ether}, offres: data.offers}));
        setMessageScan("Relevé disponible. Rendements enregistrés dans ce navigateur.");
      } catch {
        setMessageScan("Relevé disponible. Le navigateur n’a pas pu enregistrer les rendements.");
      }
    } catch (error) {
      setMessageScan(error.message || "Scan impossible.");
    } finally {
      setLecture(false);
    }
  }

  const typesCoffres = useMemo(() => COFFRE_TYPES.map(type => {
    const offre = offresCoffres?.[type.multiplier];
    return offre ? {...type, echo: offre.cost, gains: offre.gains} : type;
  }), [offresCoffres]);

  useEffect(() => {
    try {
      const raw = localStorage.getItem("coffre-config");
      if (raw) {
        const parsed = JSON.parse(raw);
        // Migration : l'ancien format stockait une valeur par durée (h1/h6/h12/h24) ;
        // seul h1 reste pertinent désormais, les autres durées sont calculées.
        const base = parsed.h1 ?? parsed;
        setCoffreValues((prev) => ({ ...prev, ...base }));
        setOffresCoffres(parsed.offres ?? null);
      }
    } catch (err) {
      // pas de configuration de coffres sauvegardée encore
    }
  }, []);

  const updateCoffreField = (field, value) => {
    setOffresCoffres(null);
    setMessageScan("");
    setCoffreValues((prev) => ({ ...prev, [field]: value }));
  };

  const enMillions = valeur => valeur == null || valeur === "" ? "" : String(Number(valeur) / 1_000_000);
  const enUnites = millions => millions === "" ? "" : Math.round(Number(millions) * 1_000_000);

  // Ressources souhaitées : 0, 1, 2 ou 3 champs peuvent être remplis.
  const [coffreObjectifFer, setCoffreObjectifFer] = useState("");
  const [coffreObjectifCristal, setCoffreObjectifCristal] = useState("");
  const [coffreObjectifEther, setCoffreObjectifEther] = useState("");
  const [coffreObjectifSavedAt, setCoffreObjectifSavedAt] = useState(null);

  useEffect(() => {
    try {
      const raw = localStorage.getItem("coffre-objectif-config");
      if (raw) {
        const parsed = JSON.parse(raw);
        setCoffreObjectifFer(enMillions(parsed.fer));
        setCoffreObjectifCristal(enMillions(parsed.cristal));
        setCoffreObjectifEther(enMillions(parsed.ether));
      }
    } catch (err) {
      // pas de ressources souhaitées sauvegardées encore
    }
  }, []);

  const saveCoffreObjectif = () => {
    try {
      localStorage.setItem(
        "coffre-objectif-config",
        JSON.stringify({ fer: enUnites(coffreObjectifFer), cristal: enUnites(coffreObjectifCristal), ether: enUnites(coffreObjectifEther) })
      );
      setCoffreObjectifSavedAt(Date.now());
    } catch (err) {
      // stockage indisponible (mode privé, quota...) — on ignore silencieusement
    }
  };

  const resetCoffreObjectif = () => {
    setCoffreObjectifFer("");
    setCoffreObjectifCristal("");
    setCoffreObjectifEther("");
    setCoffreObjectifSavedAt(null);
    try {
      localStorage.removeItem("coffre-objectif-config");
    } catch (err) {
      // rien à faire si la clé n'existe pas déjà
    }
  };

  // Mes données : ce que je possède déjà (stocks en millions, coffres, échos).
  const [coffreStockFer, setCoffreStockFer] = useState("");
  const [coffreStockCristal, setCoffreStockCristal] = useState("");
  const [coffreStockEther, setCoffreStockEther] = useState("");
  const [coffreInventaire, setCoffreInventaire] = useState({ h1: "", h6: "", h12: "", h24: "" });
  const [coffreEchosDisponibles, setCoffreEchosDisponibles] = useState("");
  const [coffreMesDonneesSavedAt, setCoffreMesDonneesSavedAt] = useState(null);

  const updateCoffreInventaire = (key, value) => {
    setCoffreInventaire((prev) => ({ ...prev, [key]: value }));
  };

  useEffect(() => {
    try {
      const raw = localStorage.getItem("coffre-mesdonnees-config");
      if (raw) {
        const parsed = JSON.parse(raw);
        setCoffreStockFer(enMillions(parsed.stockFer));
        setCoffreStockCristal(enMillions(parsed.stockCristal));
        setCoffreStockEther(enMillions(parsed.stockEther));
        setCoffreInventaire((prev) => ({ ...prev, ...parsed.inventaire }));
        setCoffreEchosDisponibles(parsed.echos ?? "");
      }
    } catch (err) {
      // pas de données sauvegardées encore
    }
  }, []);

  const saveCoffreMesDonnees = () => {
    try {
      localStorage.setItem(
        "coffre-mesdonnees-config",
        JSON.stringify({
          stockFer: enUnites(coffreStockFer),
          stockCristal: enUnites(coffreStockCristal),
          stockEther: enUnites(coffreStockEther),
          inventaire: coffreInventaire,
          echos: coffreEchosDisponibles,
        })
      );
      setCoffreMesDonneesSavedAt(Date.now());
    } catch (err) {
      // stockage indisponible (mode privé, quota...) — on ignore silencieusement
    }
  };

  const resetCoffreMesDonnees = () => {
    setCoffreStockFer("");
    setCoffreStockCristal("");
    setCoffreStockEther("");
    setCoffreInventaire({ h1: "", h6: "", h12: "", h24: "" });
    setCoffreEchosDisponibles("");
    setCoffreMesDonneesSavedAt(null);
    try {
      localStorage.removeItem("coffre-mesdonnees-config");
    } catch (err) {
      // rien à faire si la clé n'existe pas déjà
    }
  };

  // --- Calculateur fret pillier : fret du Grand Transporteur + quantité par ressource ---
  const [pillierFer, setPillierFer] = useState("");
  const [pillierCristal, setPillierCristal] = useState("");
  const [pillierEther, setPillierEther] = useState("");
  // "" (aucune) | "ia" | "joueurs" — mutuellement exclusif.
  const [pillierCible, setPillierCible] = useState("");

  const PILLIER_TAUX = { ia: 0.75, joueurs: 0.5 };

  const [build, setBuild] = useState({
    infraId: "",
    coqueId: "",
    coqueQty: 1,
    reacteurId: "",
    reacteurQty: 1,
    armeId: "",
    armeQty: 1,
    bouclierId: "",
    bouclierQty: 0,
    piloteId: "",
    informaticienId: "",
    technicienId: "",
  });

  const byCategory = (cat) => library.filter((c) => c.category === cat);

  const findById = (id) => library.find((c) => String(c.id) === String(id));

  const cheapestOfType = (type) => {
    const items = library.filter((c) => c.category === "personnel" && c.personnelType === type);
    if (!items.length) return null;
    return items.reduce((min, cur) => (cur.cost < min.cost ? cur : min), items[0]);
  };

  const computeTotals = (b) => {
    const infra = findById(b.infraId);
    const coque = findById(b.coqueId);
    const reacteur = findById(b.reacteurId);
    const arme = findById(b.armeId);
    const bouclier = b.bouclierId ? findById(b.bouclierId) : null;
    const pilote = findById(b.piloteId);
    const informaticien = findById(b.informaticienId);
    const technicien = findById(b.technicienId);

    if (!infra || !coque || !reacteur || !arme || !pilote || !informaticien || !technicien) return null;

    const volumeUsed =
      coque.volume * b.coqueQty +
      reacteur.volume * b.reacteurQty +
      arme.volume * b.armeQty +
      (bouclier ? bouclier.volume * b.bouclierQty : 0);

    const fret = infra.volume - volumeUsed;

    const pr = infra.personnelRequis;
    const personnelCost =
      pr.pilote * pilote.cost + pr.informaticien * informaticien.cost + pr.technicien * technicien.cost;

    const cost =
      infra.cost +
      coque.cost * b.coqueQty +
      reacteur.cost * b.reacteurQty +
      arme.cost * b.armeQty +
      (bouclier ? bouclier.cost * b.bouclierQty : 0) +
      personnelCost;

    return {
      infra,
      coque,
      reacteur,
      arme,
      bouclier,
      pilote,
      informaticien,
      technicien,
      volumeUsed,
      fret,
      cost,
      ratio: cost > 0 ? fret / cost : 0,
      vitesse: reacteur.vitesse * b.reacteurQty,
      valid: fret >= 0,
    };
  };

  const canBuild =
    byCategory("infrastructure").length &&
    byCategory("coque").length &&
    byCategory("reacteur").length &&
    byCategory("arme").length &&
    cheapestOfType("Pilote") &&
    cheapestOfType("Informaticien") &&
    cheapestOfType("Technicien");

  // Libellé de ratio cliquable : affiche au clic la formule et sa signification
  // (voir RATIO_INFO). Un seul popover ouvert à la fois dans toute la page.
  const [openRatioInfo, setOpenRatioInfo] = useState(null);
  const [ratioInfoCoords, setRatioInfoCoords] = useState(null);
  const RatioLabel = ({ id, className, style, align = "left" }) => {
    const info = RATIO_INFO[id];
    const isOpen = openRatioInfo === id;
    const btnRef = useRef(null);

    const toggle = () => {
      if (!isOpen && btnRef.current) {
        const r = btnRef.current.getBoundingClientRect();
        setRatioInfoCoords({ top: r.bottom + 6, left: r.left, right: window.innerWidth - r.right });
      }
      setOpenRatioInfo(isOpen ? null : id);
    };

    return (
      <span className="relative inline-block">
        <button
          ref={btnRef}
          type="button"
          onClick={toggle}
          className={className}
          style={{
            ...style,
            cursor: "pointer",
            textDecoration: "underline",
            textDecorationStyle: "dotted",
            textDecorationColor: "#5A6673",
            textUnderlineOffset: "3px",
          }}
        >
          {info.label}
        </button>
        {isOpen && ratioInfoCoords && (
          <div
            className="fixed z-50 p-3 rounded-lg text-left normal-case"
            style={{
              top: ratioInfoCoords.top,
              ...(align === "right" ? { right: ratioInfoCoords.right } : { left: ratioInfoCoords.left }),
              width: 260,
              background: "var(--bg-base)",
              border: "1px solid var(--accent)",
              boxShadow: "0 10px 30px rgba(0,0,0,0.5)",
              fontWeight: 400,
              letterSpacing: "normal",
            }}
          >
            <p className="text-[11px] mb-1" style={{ color: "var(--accent)", fontWeight: 600 }}>
              Formule
            </p>
            <p className="text-xs mb-2" style={{ color: "var(--text-primary)", fontFamily: "'JetBrains Mono', monospace" }}>
              {info.formule}
            </p>
            <p className="text-[11px] mb-1" style={{ color: "var(--accent)", fontWeight: 600 }}>
              Signification
            </p>
            <p className="text-xs" style={{ color: "var(--text-secondary)" }}>
              {info.sens}
            </p>
          </div>
        )}
      </span>
    );
  };

  // Optimiseur par caractéristiques : cherche, parmi toutes les combinaisons de
  // composants disponibles, celle qui atteint les seuils minimums demandés
  // (attaque, blindage, bouclier, fret, vitesse) au coût pondéré le plus bas,
  // en respectant la règle bouclier ≤ blindage et la contrainte de volume.
  const optimizedShip = useMemo(() => {
    if (!canBuild) return { status: "empty" };

    const attaqueMin = parseFloat(optTargets.attaqueMin) || 0;
    const blindageMin = parseFloat(optTargets.blindageMin) || 0;
    const bouclierMin = parseFloat(optTargets.bouclierMin) || 0;
    const fretTarget = parseFloat(optTargets.fretMin) || 0;

    const infras = optFixedInfra
      ? [findById(optInfraId)].filter(Boolean)
      : byCategory("infrastructure");
    const coques = byCategory("coque");
    const reacteur = optReacteurId ? findById(optReacteurId) : null;
    const armes = byCategory("arme");
    const boucliers = byCategory("bouclier");
    const pilote = cheapestOfType("Pilote");
    const informaticien = cheapestOfType("Informaticien");
    const technicien = cheapestOfType("Technicien");

    if (!infras.length) return { status: "noInfra" };
    if (!reacteur) return { status: "noReacteur" };

    const reacteurQty = optReacteurQty;
    const fretMode = optFretMode;
    let best = null;

    for (const infra of infras) {
      const pr = infra.personnelRequis || { pilote: 0, informaticien: 0, technicien: 0 };

      for (const coque of coques) {
        if (blindageMin > 0 && coque.blindage <= 0) continue;
        const coqueQtyBase = Math.max(1, coque.blindage > 0 ? Math.ceil(blindageMin / coque.blindage) : 1);

        for (const arme of armes) {
          if (attaqueMin > 0 && arme.attaque <= 0) continue;
          const armeQty = Math.max(1, arme.attaque > 0 ? Math.ceil(attaqueMin / arme.attaque) : 1);

          const bouclierOptions = bouclierMin > 0 ? boucliers : [null];

          for (const bouclier of bouclierOptions) {
            let coqueQty = coqueQtyBase;
            let bouclierQty = 0;

            if (bouclier) {
              bouclierQty = Math.max(1, bouclier.pointsBouclier > 0 ? Math.ceil(bouclierMin / bouclier.pointsBouclier) : 1);
              const bouclierPts = bouclierQty * bouclier.pointsBouclier;
              if (coque.blindage > 0) {
                coqueQty = Math.max(coqueQty, Math.ceil(bouclierPts / coque.blindage));
              } else if (bouclierPts > 0) {
                continue; // coque sans blindage : ne peut jamais respecter bouclier ≤ blindage
              }
            }

            const volumeUsed =
              coque.volume * coqueQty +
              reacteur.volume * reacteurQty +
              arme.volume * armeQty +
              (bouclier ? bouclier.volume * bouclierQty : 0);
            const fret = infra.volume - volumeUsed;
            if (fret < 0) continue;
            if (fretTarget > 0) {
              if (fretMode === "min" && fret < fretTarget) continue;
              if (fretMode === "max" && fret > fretTarget) continue;
            }

            const attaque = arme.attaque * armeQty;
            const blindage = coque.blindage * coqueQty;
            const pointsBouclier = bouclier ? bouclier.pointsBouclier * bouclierQty : 0;
            if (pointsBouclier > blindage) continue;
            const vitesse = reacteur.vitesse * reacteurQty;

            const sum = (field) =>
              (infra[field] || 0) +
              coque[field] * coqueQty +
              reacteur[field] * reacteurQty +
              arme[field] * armeQty +
              (bouclier ? bouclier[field] * bouclierQty : 0) +
              pr.pilote * pilote[field] +
              pr.informaticien * informaticien[field] +
              pr.technicien * technicien[field];

            const fer = sum("fer");
            const cristal = sum("cristal");
            const ether = sum("ether");
            const valeurRessources = fer * 1 + cristal * 1.5 + ether * 3;

            if (!best || valeurRessources < best.valeurRessources) {
              best = {
                infra, coque, coqueQty, reacteur, reacteurQty, arme, armeQty,
                bouclier, bouclierQty, pilote, informaticien, technicien, pr,
                attaque, cadence: armeQty, blindage, pointsBouclier, vitesse,
                fret, fer, cristal, ether, valeurRessources,
              };
            }
          }
        }
      }
    }

    return best ? { status: "found", result: best } : { status: "none" };
  }, [optTargets, optFretMode, optFixedInfra, optInfraId, optReacteurId, optReacteurQty, canBuild, library]);

  const budgetOptimizedShip = useMemo(() => {
    if (!canBuild) return { status: "empty" };

    const attaqueMin = parseFloat(budgetTargets.attaqueMin) || 0;
    const blindageMin = parseFloat(budgetTargets.blindageMin) || 0;
    const bouclierMin = parseFloat(budgetTargets.bouclierMin) || 0;
    const fretTarget = parseFloat(budgetTargets.fretMin) || 0;

    const maxFer = budgetMaxFer !== "" ? parseFloat(budgetMaxFer) : null;
    const maxCristal = budgetMaxCristal !== "" ? parseFloat(budgetMaxCristal) : null;
    const maxEther = budgetMaxEther !== "" ? parseFloat(budgetMaxEther) : null;

    const infras = budgetFixedInfra
      ? [findById(budgetInfraId)].filter(Boolean)
      : byCategory("infrastructure");
    const coques = byCategory("coque");
    const reacteur = budgetReacteurId ? findById(budgetReacteurId) : null;
    const armes = byCategory("arme");
    const boucliers = byCategory("bouclier");
    const pilote = cheapestOfType("Pilote");
    const informaticien = cheapestOfType("Informaticien");
    const technicien = cheapestOfType("Technicien");

    if (!infras.length) return { status: "noInfra" };
    if (!reacteur) return { status: "noReacteur" };

    const reacteurQty = budgetReacteurQty;
    const fretMode = budgetFretMode;
    let best = null;

    for (const infra of infras) {
      const pr = infra.personnelRequis || { pilote: 0, informaticien: 0, technicien: 0 };

      for (const coque of coques) {
        if (blindageMin > 0 && coque.blindage <= 0) continue;
        const coqueQtyBase = Math.max(1, coque.blindage > 0 ? Math.ceil(blindageMin / coque.blindage) : 1);

        for (const arme of armes) {
          if (attaqueMin > 0 && arme.attaque <= 0) continue;
          const armeQty = Math.max(1, arme.attaque > 0 ? Math.ceil(attaqueMin / arme.attaque) : 1);

          const bouclierOptions = bouclierMin > 0 ? boucliers : [null, ...boucliers];

          for (const bouclier of bouclierOptions) {
            let coqueQty = coqueQtyBase;
            let bouclierQty = 0;

            if (bouclier) {
              bouclierQty = Math.max(1, bouclier.pointsBouclier > 0 ? Math.ceil(bouclierMin / bouclier.pointsBouclier) : 1);
              const bouclierPts = bouclierQty * bouclier.pointsBouclier;
              if (coque.blindage > 0) {
                coqueQty = Math.max(coqueQty, Math.ceil(bouclierPts / coque.blindage));
              } else if (bouclierPts > 0) {
                continue; // coque sans blindage : ne peut jamais respecter bouclier ≤ blindage
              }
            }

            const volumeUsed =
              coque.volume * coqueQty +
              reacteur.volume * reacteurQty +
              arme.volume * armeQty +
              (bouclier ? bouclier.volume * bouclierQty : 0);
            const fret = infra.volume - volumeUsed;
            if (fret < 0) continue;
            if (fretTarget > 0) {
              if (fretMode === "min" && fret < fretTarget) continue;
              if (fretMode === "max" && fret > fretTarget) continue;
            }

            const attaque = arme.attaque * armeQty;
            const blindage = coque.blindage * coqueQty;
            const pointsBouclier = bouclier ? bouclier.pointsBouclier * bouclierQty : 0;
            if (pointsBouclier > blindage) continue;
            const vitesse = reacteur.vitesse * reacteurQty;

            const sum = (field) =>
              (infra[field] || 0) +
              coque[field] * coqueQty +
              reacteur[field] * reacteurQty +
              arme[field] * armeQty +
              (bouclier ? bouclier[field] * bouclierQty : 0) +
              pr.pilote * pilote[field] +
              pr.informaticien * informaticien[field] +
              pr.technicien * technicien[field];

            const fer = sum("fer");
            const cristal = sum("cristal");
            const ether = sum("ether");
            if (maxFer !== null && fer > maxFer) continue;
            if (maxCristal !== null && cristal > maxCristal) continue;
            if (maxEther !== null && ether > maxEther) continue;
            const valeurRessources = fer * 1 + cristal * 1.5 + ether * 3;

            const survie = blindage + pointsBouclier;
            const ratioCombat = valeurRessources > 0 ? (attaque * survie) / valeurRessources : 0;

            if (!best || ratioCombat > best.ratioCombat) {
              best = {
                infra, coque, coqueQty, reacteur, reacteurQty, arme, armeQty,
                bouclier, bouclierQty, pilote, informaticien, technicien, pr,
                attaque, cadence: armeQty, blindage, pointsBouclier, vitesse,
                fret, fer, cristal, ether, valeurRessources, ratioCombat,
              };
            }
          }
        }
      }
    }

    return best ? { status: "found", result: best } : { status: "none" };
  }, [budgetTargets, budgetFretMode, budgetMaxFer, budgetMaxCristal, budgetMaxEther, budgetFixedInfra, budgetInfraId, budgetReacteurId, budgetReacteurQty, canBuild, library]);

  const OBJECTIVE_LABELS = {
    ratioCombat: "Ratio combat",
    attaque: "Attaque",
    survie: "Survie (blindage + bouclier)",
    vitesse: "Vitesse",
    fret: "Fret",
    coutMin: "Coût le plus bas",
  };

  const rankedShips = useMemo(() => {
    if (!canBuild) return { status: "empty", list: [] };

    const attaqueMin = parseFloat(rankTargets.attaqueMin) || 0;
    const blindageMin = parseFloat(rankTargets.blindageMin) || 0;
    const bouclierMin = parseFloat(rankTargets.bouclierMin) || 0;
    const fretTarget = parseFloat(rankTargets.fretMin) || 0;

    const infras = rankFixedInfra
      ? [findById(rankInfraId)].filter(Boolean)
      : byCategory("infrastructure");
    const coques = byCategory("coque");
    const reacteur = rankReacteurId ? findById(rankReacteurId) : null;
    const armes = byCategory("arme");
    const boucliers = byCategory("bouclier");
    const pilote = cheapestOfType("Pilote");
    const informaticien = cheapestOfType("Informaticien");
    const technicien = cheapestOfType("Technicien");

    if (!infras.length) return { status: "noInfra", list: [] };
    if (!reacteur) return { status: "noReacteur", list: [] };

    const reacteurQty = rankReacteurQty;
    const fretMode = rankFretMode;
    const candidates = [];

    for (const infra of infras) {
      const pr = infra.personnelRequis || { pilote: 0, informaticien: 0, technicien: 0 };

      for (const coque of coques) {
        if (blindageMin > 0 && coque.blindage <= 0) continue;
        const coqueQtyBase = Math.max(1, coque.blindage > 0 ? Math.ceil(blindageMin / coque.blindage) : 1);

        for (const arme of armes) {
          if (attaqueMin > 0 && arme.attaque <= 0) continue;
          const armeQty = Math.max(1, arme.attaque > 0 ? Math.ceil(attaqueMin / arme.attaque) : 1);

          const bouclierOptions = bouclierMin > 0 ? boucliers : [null, ...boucliers];

          for (const bouclier of bouclierOptions) {
            let coqueQty = coqueQtyBase;
            let bouclierQty = 0;

            if (bouclier) {
              bouclierQty = Math.max(1, bouclier.pointsBouclier > 0 ? Math.ceil(bouclierMin / bouclier.pointsBouclier) : 1);
              const bouclierPts = bouclierQty * bouclier.pointsBouclier;
              if (coque.blindage > 0) {
                coqueQty = Math.max(coqueQty, Math.ceil(bouclierPts / coque.blindage));
              } else if (bouclierPts > 0) {
                continue; // coque sans blindage : ne peut jamais respecter bouclier ≤ blindage
              }
            }

            const volumeUsed =
              coque.volume * coqueQty +
              reacteur.volume * reacteurQty +
              arme.volume * armeQty +
              (bouclier ? bouclier.volume * bouclierQty : 0);
            const fret = infra.volume - volumeUsed;
            if (fret < 0) continue;
            if (fretTarget > 0) {
              if (fretMode === "min" && fret < fretTarget) continue;
              if (fretMode === "max" && fret > fretTarget) continue;
            }

            const attaque = arme.attaque * armeQty;
            const blindage = coque.blindage * coqueQty;
            const pointsBouclier = bouclier ? bouclier.pointsBouclier * bouclierQty : 0;
            if (pointsBouclier > blindage) continue;
            const vitesse = reacteur.vitesse * reacteurQty;

            const sum = (field) =>
              (infra[field] || 0) +
              coque[field] * coqueQty +
              reacteur[field] * reacteurQty +
              arme[field] * armeQty +
              (bouclier ? bouclier[field] * bouclierQty : 0) +
              pr.pilote * pilote[field] +
              pr.informaticien * informaticien[field] +
              pr.technicien * technicien[field];

            const fer = sum("fer");
            const cristal = sum("cristal");
            const ether = sum("ether");
            const valeurRessources = fer * 1 + cristal * 1.5 + ether * 3;
            const survie = blindage + pointsBouclier;
            const ratioCombat = valeurRessources > 0 ? (attaque * survie) / valeurRessources : 0;

            candidates.push({
              infra, coque, coqueQty, reacteur, reacteurQty, arme, armeQty,
              bouclier, bouclierQty, pilote, informaticien, technicien, pr,
              attaque, cadence: armeQty, blindage, pointsBouclier, vitesse,
              fret, fer, cristal, ether, valeurRessources, survie, ratioCombat,
            });
          }
        }
      }
    }

    if (!candidates.length) return { status: "none", list: [] };

    const score = (c) => (rankObjective === "coutMin" ? -c.valeurRessources : c[rankObjective]);
    candidates.sort((a, b) => score(b) - score(a));

    return { status: "found", list: candidates.slice(0, 10) };
  }, [rankTargets, rankFretMode, rankFixedInfra, rankInfraId, rankReacteurId, rankReacteurQty, rankObjective, canBuild, library]);

  return (
    <div className="atelier-content">
        {activeTab === "concepteur" && (
          <>
        <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
          Coût pondéré = fer×1 + cristal×1,5 + éther×3. Fret = volume de l'infrastructure − volume
          consommé par coque, réacteur, arme et bouclier. Le personnel ne consomme pas de volume.
        </p>

        <div
          className="flex gap-1 mb-8 p-1 rounded-xl w-full sm:w-fit"
          style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
        >
          {[
            { key: "manuel", label: "Composants manuels" },
            { key: "optimise", label: "Optimisation par caractéristiques" },
            { key: "budget", label: "Optimisation par budget ressources" },
            { key: "classement", label: "Classement par critère" },
          ].map((v) => (
            <button
              key={v.key}
              onClick={() => setConceptionView(v.key)}
              className="px-4 py-2 rounded-lg text-sm font-medium transition-all whitespace-nowrap"
              style={{
                background: conceptionView === v.key ? "var(--accent)" : "transparent",
                color: conceptionView === v.key ? "var(--bg-base)" : "var(--text-secondary)",
              }}
            >
              {v.label}
            </button>
          ))}
        </div>

        {conceptionView === "manuel" && shipType === "attaque" && (
          <section
            className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
            style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
          >
            <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
              Conception modèle de vaisseaux
            </h2>
            <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
              Compose un vaisseau en choisissant chaque composant, sa quantité et son personnel.
              L'outil calcule le coût en ressources par point de chaque statistique : plus le
              ratio est bas, plus la stat est économique sur ce design.
            </p>

            {!canBuild ? (
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                Composants insuffisants pour la conception.
              </p>
            ) : (
              <>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-5">
                {/* Infrastructure */}
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Infrastructure
                  </label>
                  <select
                    value={build.infraId}
                    onChange={(e) => setBuild((b) => ({ ...b, infraId: e.target.value }))}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  >
                    <option value="">—</option>
                    {byCategory("infrastructure").map((i) => (
                      <option key={i.id} value={i.id}>
                        {i.name} (vol. {fmtNum(i.volume)}, pers. {i.personnelRequis.pilote}P/
                        {i.personnelRequis.informaticien}I/{i.personnelRequis.technicien}T)
                      </option>
                    ))}
                  </select>
                </div>

                {/* Coque */}
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Coque
                  </label>
                  <div className="flex gap-2">
                    <select
                      value={build.coqueId}
                      onChange={(e) => setBuild((b) => ({ ...b, coqueId: e.target.value }))}
                      className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    >
                      <option value="">—</option>
                      {byCategory("coque").map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name} (vol. {fmtNum(c.volume)})
                        </option>
                      ))}
                    </select>
                    <input
                      type="number"
                      min="1"
                      value={build.coqueQty}
                      onChange={(e) =>
                        setBuild((b) => ({ ...b, coqueQty: parseInt(e.target.value) || 1 }))
                      }
                      className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                </div>

                {/* Réacteur */}
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Réacteur (max 2)
                  </label>
                  <div className="flex gap-2">
                    <select
                      value={build.reacteurId}
                      onChange={(e) => setBuild((b) => ({ ...b, reacteurId: e.target.value }))}
                      className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    >
                      <option value="">—</option>
                      {byCategory("reacteur").map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.name} (vol. {fmtNum(r.volume)}, vit. {fmtNum(r.vitesse)})
                        </option>
                      ))}
                    </select>
                    <select
                      value={build.reacteurQty}
                      onChange={(e) =>
                        setBuild((b) => ({ ...b, reacteurQty: parseInt(e.target.value) }))
                      }
                      className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40 disabled:opacity-60"
                      style={inputStyle}
                    >
                      <option value={1}>1</option>
                      <option value={2}>2</option>
                    </select>
                  </div>
                </div>

                {/* Arme */}
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Arme
                  </label>
                  <div className="flex gap-2">
                    <select
                      value={build.armeId}
                      onChange={(e) => setBuild((b) => ({ ...b, armeId: e.target.value }))}
                      className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    >
                      <option value="">—</option>
                      {byCategory("arme").map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.name} (vol. {fmtNum(a.volume)})
                        </option>
                      ))}
                    </select>
                    <input
                      type="number"
                      min="1"
                      value={build.armeQty}
                      onChange={(e) =>
                        setBuild((b) => ({ ...b, armeQty: parseInt(e.target.value) || 1 }))
                      }
                      className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                </div>

                {/* Bouclier */}
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Bouclier (optionnel)
                  </label>
                  <div className="flex gap-2">
                    <select
                      value={build.bouclierId}
                      onChange={(e) =>
                        setBuild((b) => ({
                          ...b,
                          bouclierId: e.target.value,
                          bouclierQty: e.target.value ? Math.max(1, b.bouclierQty) : 0,
                        }))
                      }
                      className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    >
                      <option value="">Aucun</option>
                      {byCategory("bouclier").map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name} (vol. {fmtNum(s.volume)})
                        </option>
                      ))}
                    </select>
                    <input
                      type="number"
                      min="0"
                      disabled={!build.bouclierId}
                      value={build.bouclierQty}
                      onChange={(e) =>
                        setBuild((b) => ({ ...b, bouclierQty: parseInt(e.target.value) || 0 }))
                      }
                      className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40 disabled:opacity-40"
                      style={inputStyle}
                    />
                  </div>
                </div>
              </div>
                {(() => {
                  const infra = build.infraId ? findById(build.infraId) : null;
                  const coque = build.coqueId ? findById(build.coqueId) : null;
                  const reacteur = build.reacteurId ? findById(build.reacteurId) : null;
                  const arme = build.armeId ? findById(build.armeId) : null;
                  const bouclier = build.bouclierId ? findById(build.bouclierId) : null;
                  const pilote = cheapestOfType("Pilote");
                  const informaticien = cheapestOfType("Informaticien");
                  const technicien = cheapestOfType("Technicien");

                  if (!infra) {
                    return (
                      <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                        Choisis au moins une infrastructure pour voir les résultats.
                      </p>
                    );
                  }

                  const pr = infra.personnelRequis || { pilote: 0, informaticien: 0, technicien: 0 };

                  const sum = (field) =>
                    (infra[field] || 0) +
                    (coque ? (coque[field] || 0) * build.coqueQty : 0) +
                    (reacteur ? (reacteur[field] || 0) * build.reacteurQty : 0) +
                    (arme ? (arme[field] || 0) * build.armeQty : 0) +
                    (bouclier ? (bouclier[field] || 0) * build.bouclierQty : 0) +
                    (pilote ? (pilote[field] || 0) * pr.pilote : 0) +
                    (informaticien ? (informaticien[field] || 0) * pr.informaticien : 0) +
                    (technicien ? (technicien[field] || 0) * pr.technicien : 0);

                  const fer = sum("fer");
                  const cristal = sum("cristal");
                  const ether = sum("ether");
                  const valeurRessources = fer * 1 + cristal * 1.5 + ether * 3;

                  const volumeUsed =
                    (coque ? coque.volume * build.coqueQty : 0) +
                    (reacteur ? reacteur.volume * build.reacteurQty : 0) +
                    (arme ? arme.volume * build.armeQty : 0) +
                    (bouclier ? bouclier.volume * build.bouclierQty : 0);
                  const fret = infra.volume - volumeUsed;

                  const attaque = arme ? arme.attaque * build.armeQty : 0;
                  const cadence = build.armeQty;
                  const degatsParTir = arme ? arme.attaque : 0;
                  const blindage = coque ? coque.blindage * build.coqueQty : 0;
                  const pointsBouclier = bouclier ? bouclier.pointsBouclier * build.bouclierQty : 0;
                  const vitesse = reacteur ? reacteur.vitesse * build.reacteurQty : 0;
                  const survie = blindage + pointsBouclier;

                  const ratio = (stat) => (stat > 0 ? valeurRessources / stat : null);
                  const fmt = (v) => (v === null ? "—" : fmtNum(v, 2));
                  const ratioFretCout = valeurRessources > 0 ? fret / valeurRessources : 0;

                  const stats = [
                    { label: "Attaque", value: attaque, ratio: ratio(attaque) },
                    { label: "Blindage", value: blindage, ratio: ratio(blindage) },
                    { label: "Bouclier", value: pointsBouclier, ratio: ratio(pointsBouclier) },
                    { label: "Survie (blindage + bouclier)", value: survie, ratio: ratio(survie) },
                    { label: "Fret", value: fret, ratio: ratio(fret) },
                  ];

                  return (
                    <>

                      <div
                        className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs rounded p-4 mb-4"
                        style={{
                          fontFamily: "'JetBrains Mono', monospace",
                          background: volumeUsed > infra.volume ? "rgba(224, 120, 86, 0.08)" : "var(--bg-surface)",
                          border: volumeUsed > infra.volume ? "1px solid var(--state-warn)" : "1px solid var(--border)",
                        }}
                      >
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Volume utilisé</p>
                          <p style={{ color: volumeUsed > infra.volume ? "var(--state-warn)" : "var(--text-primary)", fontSize: 15 }}>
                            {fmtNum(volumeUsed)} / {fmtNum(infra.volume)}
                          </p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Cadence de tir</p>
                          <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(cadence)}</p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Dégâts par tir</p>
                          <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(degatsParTir)}</p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Vitesse</p>
                          <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>
                            {fmtNum(vitesse)}
                          </p>
                        </div>
                        <div>
                          <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioFretCout" /></div>
                          <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>
                            {fmtNum(ratioFretCout, 3)}
                          </p>
                        </div>
                        <div>
                          <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioCombat" /></div>
                          <p style={{ color: "var(--accent)", fontSize: 15, fontWeight: 600 }}>
                            {fmtNum(valeurRessources > 0 ? (attaque * survie) / valeurRessources : 0, 3)}
                          </p>
                        </div>
                        <div>
                          <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioEquilibre" /></div>
                          <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>
                            {attaque > 0 ? fmtNum(survie / attaque, 2) : "—"}
                          </p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Valeur ressources</p>
                          <p style={{ color: "var(--accent)", fontSize: 15, fontWeight: 600 }}>
                            {fmtNum(valeurRessources)}
                          </p>
                        </div>
                        <div className="col-span-2 sm:col-span-4">
                          <p style={{ color: "var(--text-muted)" }}>Coût ressources (fer/cristal/éther)</p>
                          <p style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                            F: {fmtNum(fer)} · C: {fmtNum(cristal)} · E: {fmtNum(ether)}
                          </p>
                        </div>
                        <div className="col-span-2 sm:col-span-4">
                          <p style={{ color: "var(--text-muted)" }}>Personnel requis</p>
                          <p style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                            {pr.pilote} × Pilote · {pr.informaticien} × Informaticien ·{" "}
                            {pr.technicien} × Technicien
                          </p>
                        </div>
                      </div>

                      {volumeUsed > infra.volume && (
                        <p className="text-xs mb-3" style={{ color: "var(--state-warn)" }}>
                          Volume dépassé : cette configuration ne tient pas dans l'infrastructure
                          choisie (le fret devient négatif).
                        </p>
                      )}

                      {pointsBouclier > blindage && (
                        <p className="text-xs mb-3" style={{ color: "var(--state-warn)" }}>
                          Bouclier supérieur au blindage : règle de conception invalide (le bouclier
                          ne peut pas dépasser les points de blindage).
                        </p>
                      )}

                      <div className="rounded-xl overflow-hidden border border-white/5" style={{ border: "1px solid var(--border-strong)" }}>
                        <div className="overflow-x-auto">
                          <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                            <thead>
                              <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
                                <th className="text-left px-3 py-2 font-medium">Statistique</th>
                                <th className="text-right px-3 py-2 font-medium">Valeur du vaisseau</th>
                                <th className="text-right px-3 py-2 font-medium">
                                  <RatioLabel id="coutParPoint" align="right" />
                                </th>
                              </tr>
                            </thead>
                            <tbody>
                              {stats.map((s, i) => (
                                <tr
                                  key={s.label}
                                  style={{
                                    background: i % 2 === 0 ? "var(--bg-surface)" : "var(--bg-elevated)",
                                    borderTop: "1px solid var(--border)",
                                  }}
                                >
                                  <td className="px-3 py-2" style={{ color: "var(--text-primary)" }}>{s.label}</td>
                                  <td
                                    className="text-right px-3 py-2"
                                    style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}
                                  >
                                    {fmtNum(s.value)}
                                  </td>
                                  <td
                                    className="text-right px-3 py-2 font-semibold"
                                    style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--accent)" }}
                                  >
                                    {fmt(s.ratio)}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>

                      <p className="text-[11px] mt-3" style={{ color: "var(--text-muted)" }}>
                        Coût par point = valeur ressources totale du vaisseau ÷ valeur de la stat.
                        Chaque ratio répartit donc le coût complet du vaisseau sur une stat à la
                        fois : c'est une mesure de ce que "coûte" chaque point de cette stat sur ce
                        design, pas une décomposition du coût entre les stats.
                      </p>

                    </>
                  );
                })()}
              </>
            )}
          </section>
        )}

        {conceptionView === "optimise" && (
          <section
            className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
            style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
          >
            <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
              Optimisation par caractéristiques
            </h2>
            <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
              Entre les seuils minimums souhaités (laisse vide ce qui n'a pas d'importance).
              L'outil teste toutes les combinaisons de composants disponibles et retourne
              la moins chère qui les atteint, en respectant la règle bouclier ≤ blindage.
            </p>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4">
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Attaque min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={optTargets.attaqueMin}
                  onChange={(e) => setOptTargets((t) => ({ ...t, attaqueMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Blindage min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={optTargets.blindageMin}
                  onChange={(e) => setOptTargets((t) => ({ ...t, blindageMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Bouclier min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={optTargets.bouclierMin}
                  onChange={(e) => setOptTargets((t) => ({ ...t, bouclierMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Fret {optFretMode === "min" ? "min." : "max."}
                  </label>
                  <div className="flex rounded overflow-hidden" style={{ border: "1px solid var(--border-strong)" }}>
                    <button
                      type="button"
                      onClick={() => setOptFretMode("min")}
                      className="px-2 py-0.5 text-[10px] font-medium"
                      style={{
                        background: optFretMode === "min" ? "var(--accent)" : "transparent",
                        color: optFretMode === "min" ? "var(--bg-base)" : "var(--text-secondary)",
                      }}
                    >
                      Min
                    </button>
                    <button
                      type="button"
                      onClick={() => setOptFretMode("max")}
                      className="px-2 py-0.5 text-[10px] font-medium"
                      style={{
                        background: optFretMode === "max" ? "var(--accent)" : "transparent",
                        color: optFretMode === "max" ? "var(--bg-base)" : "var(--text-secondary)",
                      }}
                    >
                      Max
                    </button>
                  </div>
                </div>
                <input
                  type="number"
                  min="0"
                  value={optTargets.fretMin}
                  onChange={(e) => setOptTargets((t) => ({ ...t, fretMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
            </div>

            <div className="mb-4 max-w-xs">
              <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                Réacteur (détermine la vitesse — pas de seuil, tu choisis le composant)
              </label>
              <div className="flex gap-2">
                <select
                  value={optReacteurId}
                  onChange={(e) => setOptReacteurId(e.target.value)}
                  className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  <option value="">—</option>
                  {byCategory("reacteur").map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} (vol. {fmtNum(r.volume)}, vit. {fmtNum(r.vitesse)})
                    </option>
                  ))}
                </select>
                <select
                  value={optReacteurQty}
                  onChange={(e) => setOptReacteurQty(parseInt(e.target.value))}
                  className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  <option value={1}>1</option>
                  <option value={2}>2</option>
                </select>
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs mb-4" style={{ color: "var(--text-secondary)" }}>
              <input
                type="checkbox"
                checked={optFixedInfra}
                onChange={(e) => setOptFixedInfra(e.target.checked)}
              />
              Je choisis moi-même l'infrastructure (sinon l'outil la choisit automatiquement)
            </label>

            {optFixedInfra && (
              <div className="mb-4 max-w-xs">
                <select
                  value={optInfraId}
                  onChange={(e) => setOptInfraId(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  <option value="">—</option>
                  {byCategory("infrastructure").map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name} (vol. {fmtNum(i.volume)})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {optimizedShip.status === "empty" && (
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                Composants insuffisants pour la conception (une infrastructure, une coque, un
                réacteur, une arme et le personnel).
              </p>
            )}

            {optimizedShip.status === "noInfra" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Choisis une infrastructure dans la liste ci-dessus.
              </p>
            )}

            {optimizedShip.status === "noReacteur" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Choisis un réacteur dans la liste ci-dessus.
              </p>
            )}

            {optimizedShip.status === "none" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Aucune configuration disponible n'atteint ces seuils (essaie de réduire un
                seuil, d'ajouter des composants plus puissants, ou de ne pas fixer
                l'infrastructure).
              </p>
            )}

            {optimizedShip.status === "found" && (() => {
              const r = optimizedShip.result;
              const survie = r.blindage + r.pointsBouclier;
              const ratioFretCout = r.valeurRessources > 0 ? r.fret / r.valeurRessources : 0;
              const ratioCombat = r.valeurRessources > 0 ? (r.attaque * survie) / r.valeurRessources : 0;
              const ratioEquilibre = r.attaque > 0 ? survie / r.attaque : null;
              const ratio = (stat) => (stat > 0 ? r.valeurRessources / stat : null);
              const fmt = (v) => (v === null ? "—" : fmtNum(v, 2));
              const stats = [
                { label: "Attaque", value: r.attaque, ratio: ratio(r.attaque) },
                { label: "Blindage", value: r.blindage, ratio: ratio(r.blindage) },
                { label: "Bouclier", value: r.pointsBouclier, ratio: ratio(r.pointsBouclier) },
                { label: "Survie (blindage + bouclier)", value: survie, ratio: ratio(survie) },
                { label: "Fret", value: r.fret, ratio: ratio(r.fret) },
              ];
              return (
                <>
                  <div className="rounded-xl overflow-hidden border border-white/5 mb-4" style={{ border: "1px solid var(--border-strong)" }}>
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                        <tbody>
                          <tr style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Infrastructure</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.infra.name}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)", background: "var(--bg-elevated)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Coque</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.coque.name} × {r.coqueQty}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Réacteur</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.reacteur.name} × {r.reacteurQty}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)", background: "var(--bg-elevated)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Arme</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.arme.name} × {r.armeQty}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Bouclier</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>
                              {r.bouclier ? `${r.bouclier.name} × ${r.bouclierQty}` : "Aucun"}
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div
                    className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs rounded p-4 mb-4"
                    style={{ fontFamily: "'JetBrains Mono', monospace", background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                  >
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Attaque</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.attaque)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Blindage</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.blindage)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Bouclier</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.pointsBouclier)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Fret</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.fret)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Vitesse</p>
                      <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>{fmtNum(r.vitesse)}</p>
                    </div>
                    <div>
                      <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioFretCout" /></div>
                      <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>{fmtNum(ratioFretCout, 3)}</p>
                    </div>
                    <div>
                      <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioCombat" /></div>
                      <p style={{ color: "var(--accent)", fontSize: 15, fontWeight: 600 }}>{fmtNum(ratioCombat, 3)}</p>
                    </div>
                    <div>
                      <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioEquilibre" /></div>
                      <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>
                        {ratioEquilibre === null ? "—" : fmtNum(ratioEquilibre, 2)}
                      </p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Valeur ressources</p>
                      <p style={{ color: "var(--accent)", fontSize: 15, fontWeight: 600 }}>
                        {fmtNum(r.valeurRessources)}
                      </p>
                    </div>
                    <div className="col-span-2 sm:col-span-4">
                      <p style={{ color: "var(--text-muted)" }}>Coût ressources (fer/cristal/éther)</p>
                      <p style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                        F: {fmtNum(r.fer)} · C: {fmtNum(r.cristal)} · E: {fmtNum(r.ether)}
                      </p>
                    </div>
                  </div>

                  <div className="rounded-xl overflow-hidden border border-white/5 mb-4" style={{ border: "1px solid var(--border-strong)" }}>
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                        <thead>
                          <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
                            <th className="text-left px-3 py-2 font-medium">Statistique</th>
                            <th className="text-right px-3 py-2 font-medium">Valeur du vaisseau</th>
                            <th className="text-right px-3 py-2 font-medium">
                              <RatioLabel id="coutParPoint" align="right" />
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {stats.map((s, i) => (
                            <tr
                              key={s.label}
                              style={{
                                background: i % 2 === 0 ? "var(--bg-surface)" : "var(--bg-elevated)",
                                borderTop: "1px solid var(--border)",
                              }}
                            >
                              <td className="px-3 py-2" style={{ color: "var(--text-primary)" }}>{s.label}</td>
                              <td
                                className="text-right px-3 py-2"
                                style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}
                              >
                                {fmtNum(s.value)}
                              </td>
                              <td
                                className="text-right px-3 py-2 font-semibold"
                                style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--accent)" }}
                              >
                                {fmt(s.ratio)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-3">
                    <button
                      onClick={() => {
                        setBuild({
                          infraId: r.infra.id,
                          coqueId: r.coque.id,
                          coqueQty: r.coqueQty,
                          reacteurId: r.reacteur.id,
                          reacteurQty: r.reacteurQty,
                          armeId: r.arme.id,
                          armeQty: r.armeQty,
                          bouclierId: r.bouclier ? r.bouclier.id : "",
                          bouclierQty: r.bouclierQty,
                          piloteId: r.pilote.id,
                          informaticienId: r.informaticien.id,
                          technicienId: r.technicien.id,
                        });
                        setConceptionView("manuel");
                      }}
                      className="px-4 py-2 rounded text-sm font-medium hover:opacity-90"
                      style={{ background: "var(--border-strong)", color: "var(--accent)", border: "1px solid var(--border-strong)" }}
                    >
                      Charger dans Composants manuels
                    </button>
                  </div>
                </>
              );
            })()}
          </section>
        )}

        {conceptionView === "budget" && (
          <section
            className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
            style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
          >
            <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
              Optimisation par budget ressources
            </h2>
            <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
              Fixe le coût maximum acceptable par type de ressource (laisse vide ce qui n'a pas de
              limite) et les seuils minimums de statistiques à atteindre. L'outil teste toutes les
              combinaisons disponibles, écarte celles qui dépassent le budget ou n'atteignent
              pas les seuils, et retourne celle avec le meilleur Ratio combat (Attaque × Survie ÷
              Coût) parmi celles qui restent.
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-4">
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Fer max.
                </label>
                <input
                  type="number"
                  min="0"
                  value={budgetMaxFer}
                  onChange={(e) => setBudgetMaxFer(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Cristal max.
                </label>
                <input
                  type="number"
                  min="0"
                  value={budgetMaxCristal}
                  onChange={(e) => setBudgetMaxCristal(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Éther max.
                </label>
                <input
                  type="number"
                  min="0"
                  value={budgetMaxEther}
                  onChange={(e) => setBudgetMaxEther(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4">
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Attaque min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={budgetTargets.attaqueMin}
                  onChange={(e) => setBudgetTargets((t) => ({ ...t, attaqueMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Blindage min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={budgetTargets.blindageMin}
                  onChange={(e) => setBudgetTargets((t) => ({ ...t, blindageMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Bouclier min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={budgetTargets.bouclierMin}
                  onChange={(e) => setBudgetTargets((t) => ({ ...t, bouclierMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Fret {budgetFretMode === "min" ? "min." : "max."}
                  </label>
                  <div className="flex rounded overflow-hidden" style={{ border: "1px solid var(--border-strong)" }}>
                    <button
                      type="button"
                      onClick={() => setBudgetFretMode("min")}
                      className="px-2 py-0.5 text-[10px] font-medium"
                      style={{
                        background: budgetFretMode === "min" ? "var(--accent)" : "transparent",
                        color: budgetFretMode === "min" ? "var(--bg-base)" : "var(--text-secondary)",
                      }}
                    >
                      Min
                    </button>
                    <button
                      type="button"
                      onClick={() => setBudgetFretMode("max")}
                      className="px-2 py-0.5 text-[10px] font-medium"
                      style={{
                        background: budgetFretMode === "max" ? "var(--accent)" : "transparent",
                        color: budgetFretMode === "max" ? "var(--bg-base)" : "var(--text-secondary)",
                      }}
                    >
                      Max
                    </button>
                  </div>
                </div>
                <input
                  type="number"
                  min="0"
                  value={budgetTargets.fretMin}
                  onChange={(e) => setBudgetTargets((t) => ({ ...t, fretMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
            </div>

            <div className="mb-4 max-w-xs">
              <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                Réacteur (détermine la vitesse — pas de seuil, tu choisis le composant)
              </label>
              <div className="flex gap-2">
                <select
                  value={budgetReacteurId}
                  onChange={(e) => setBudgetReacteurId(e.target.value)}
                  className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  <option value="">—</option>
                  {byCategory("reacteur").map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} (vol. {fmtNum(r.volume)}, vit. {fmtNum(r.vitesse)})
                    </option>
                  ))}
                </select>
                <select
                  value={budgetReacteurQty}
                  onChange={(e) => setBudgetReacteurQty(parseInt(e.target.value))}
                  className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  <option value={1}>1</option>
                  <option value={2}>2</option>
                </select>
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs mb-4" style={{ color: "var(--text-secondary)" }}>
              <input
                type="checkbox"
                checked={budgetFixedInfra}
                onChange={(e) => setBudgetFixedInfra(e.target.checked)}
              />
              Je choisis moi-même l'infrastructure (sinon l'outil la choisit automatiquement)
            </label>

            {budgetFixedInfra && (
              <div className="mb-4 max-w-xs">
                <select
                  value={budgetInfraId}
                  onChange={(e) => setBudgetInfraId(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  <option value="">—</option>
                  {byCategory("infrastructure").map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name} (vol. {fmtNum(i.volume)})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {budgetOptimizedShip.status === "empty" && (
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                Composants insuffisants pour la conception (une infrastructure, une coque, un
                réacteur, une arme et le personnel).
              </p>
            )}

            {budgetOptimizedShip.status === "noInfra" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Choisis une infrastructure dans la liste ci-dessus.
              </p>
            )}

            {budgetOptimizedShip.status === "noReacteur" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Choisis un réacteur dans la liste ci-dessus.
              </p>
            )}

            {budgetOptimizedShip.status === "none" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Aucune configuration disponible ne respecte à la fois le budget ressources
                et les seuils minimums (essaie d'augmenter un budget, de réduire un seuil, ou de ne
                pas fixer l'infrastructure).
              </p>
            )}

            {budgetOptimizedShip.status === "found" && (() => {
              const r = budgetOptimizedShip.result;
              const survie = r.blindage + r.pointsBouclier;
              const ratioFretCout = r.valeurRessources > 0 ? r.fret / r.valeurRessources : 0;
              const ratioCombat = r.valeurRessources > 0 ? (r.attaque * survie) / r.valeurRessources : 0;
              const ratioEquilibre = r.attaque > 0 ? survie / r.attaque : null;
              const ratio = (stat) => (stat > 0 ? r.valeurRessources / stat : null);
              const fmt = (v) => (v === null ? "—" : fmtNum(v, 2));
              const stats = [
                { label: "Attaque", value: r.attaque, ratio: ratio(r.attaque) },
                { label: "Blindage", value: r.blindage, ratio: ratio(r.blindage) },
                { label: "Bouclier", value: r.pointsBouclier, ratio: ratio(r.pointsBouclier) },
                { label: "Survie (blindage + bouclier)", value: survie, ratio: ratio(survie) },
                { label: "Fret", value: r.fret, ratio: ratio(r.fret) },
              ];
              return (
                <>
                  <div className="rounded-xl overflow-hidden border border-white/5 mb-4" style={{ border: "1px solid var(--border-strong)" }}>
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                        <tbody>
                          <tr style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Infrastructure</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.infra.name}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)", background: "var(--bg-elevated)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Coque</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.coque.name} × {r.coqueQty}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Réacteur</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.reacteur.name} × {r.reacteurQty}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)", background: "var(--bg-elevated)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Arme</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.arme.name} × {r.armeQty}</td>
                          </tr>
                          <tr style={{ borderTop: "1px solid var(--border)" }}>
                            <td className="px-3 py-2" style={{ color: "var(--text-muted)" }}>Bouclier</td>
                            <td className="text-right px-3 py-2" style={{ color: "var(--text-primary)" }}>
                              {r.bouclier ? `${r.bouclier.name} × ${r.bouclierQty}` : "Aucun"}
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div
                    className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs rounded p-4 mb-4"
                    style={{ fontFamily: "'JetBrains Mono', monospace", background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                  >
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Attaque</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.attaque)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Blindage</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.blindage)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Bouclier</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.pointsBouclier)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Fret</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(r.fret)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Vitesse</p>
                      <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>{fmtNum(r.vitesse)}</p>
                    </div>
                    <div>
                      <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioFretCout" /></div>
                      <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>{fmtNum(ratioFretCout, 3)}</p>
                    </div>
                    <div>
                      <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioCombat" /></div>
                      <p style={{ color: "var(--accent)", fontSize: 15, fontWeight: 600 }}>{fmtNum(ratioCombat, 3)}</p>
                    </div>
                    <div>
                      <div style={{ color: "var(--text-muted)" }}><RatioLabel id="ratioEquilibre" /></div>
                      <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>
                        {ratioEquilibre === null ? "—" : fmtNum(ratioEquilibre, 2)}
                      </p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Valeur ressources</p>
                      <p style={{ color: "var(--accent)", fontSize: 15, fontWeight: 600 }}>
                        {fmtNum(r.valeurRessources)}
                      </p>
                    </div>
                    <div className="col-span-2 sm:col-span-4">
                      <p style={{ color: "var(--text-muted)" }}>Coût ressources (fer/cristal/éther)</p>
                      <p style={{ color: "var(--text-secondary)", fontSize: 13 }}>
                        F: {fmtNum(r.fer)} · C: {fmtNum(r.cristal)} · E: {fmtNum(r.ether)}
                      </p>
                    </div>
                  </div>

                  <div className="rounded-xl overflow-hidden border border-white/5 mb-4" style={{ border: "1px solid var(--border-strong)" }}>
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                        <thead>
                          <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
                            <th className="text-left px-3 py-2 font-medium">Statistique</th>
                            <th className="text-right px-3 py-2 font-medium">Valeur du vaisseau</th>
                            <th className="text-right px-3 py-2 font-medium">
                              <RatioLabel id="coutParPoint" align="right" />
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {stats.map((s, i) => (
                            <tr
                              key={s.label}
                              style={{
                                background: i % 2 === 0 ? "var(--bg-surface)" : "var(--bg-elevated)",
                                borderTop: "1px solid var(--border)",
                              }}
                            >
                              <td className="px-3 py-2" style={{ color: "var(--text-primary)" }}>{s.label}</td>
                              <td
                                className="text-right px-3 py-2"
                                style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}
                              >
                                {fmtNum(s.value)}
                              </td>
                              <td
                                className="text-right px-3 py-2 font-semibold"
                                style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--accent)" }}
                              >
                                {fmt(s.ratio)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-3">
                    <button
                      onClick={() => {
                        setBuild({
                          infraId: r.infra.id,
                          coqueId: r.coque.id,
                          coqueQty: r.coqueQty,
                          reacteurId: r.reacteur.id,
                          reacteurQty: r.reacteurQty,
                          armeId: r.arme.id,
                          armeQty: r.armeQty,
                          bouclierId: r.bouclier ? r.bouclier.id : "",
                          bouclierQty: r.bouclierQty,
                          piloteId: r.pilote.id,
                          informaticienId: r.informaticien.id,
                          technicienId: r.technicien.id,
                        });
                        setConceptionView("manuel");
                      }}
                      className="px-4 py-2 rounded text-sm font-medium hover:opacity-90"
                      style={{ background: "var(--border-strong)", color: "var(--accent)", border: "1px solid var(--border-strong)" }}
                    >
                      Charger dans Composants manuels
                    </button>
                  </div>
                </>
              );
            })()}
          </section>
        )}

        {conceptionView === "classement" && (
          <section
            className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
            style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
          >
            <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
              Classement par critère
            </h2>
            <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
              Entre les seuils minimums souhaités (laisse vide ce qui n'a pas d'importance) et
              choisis le critère à maximiser. L'outil teste toutes les combinaisons valides et affiche les 10 meilleures selon ce critère — pas seulement la
              première, pour que tu puisses comparer les compromis (coût, vitesse, fret...) plutôt
              que de faire confiance à un résultat unique.
            </p>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4">
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Attaque min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={rankTargets.attaqueMin}
                  onChange={(e) => setRankTargets((t) => ({ ...t, attaqueMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Blindage min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={rankTargets.blindageMin}
                  onChange={(e) => setRankTargets((t) => ({ ...t, blindageMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Bouclier min.
                </label>
                <input
                  type="number"
                  min="0"
                  value={rankTargets.bouclierMin}
                  onChange={(e) => setRankTargets((t) => ({ ...t, bouclierMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Fret {rankFretMode === "min" ? "min." : "max."}
                  </label>
                  <div className="flex rounded overflow-hidden" style={{ border: "1px solid var(--border-strong)" }}>
                    <button
                      type="button"
                      onClick={() => setRankFretMode("min")}
                      className="px-2 py-0.5 text-[10px] font-medium"
                      style={{
                        background: rankFretMode === "min" ? "var(--accent)" : "transparent",
                        color: rankFretMode === "min" ? "var(--bg-base)" : "var(--text-secondary)",
                      }}
                    >
                      Min
                    </button>
                    <button
                      type="button"
                      onClick={() => setRankFretMode("max")}
                      className="px-2 py-0.5 text-[10px] font-medium"
                      style={{
                        background: rankFretMode === "max" ? "var(--accent)" : "transparent",
                        color: rankFretMode === "max" ? "var(--bg-base)" : "var(--text-secondary)",
                      }}
                    >
                      Max
                    </button>
                  </div>
                </div>
                <input
                  type="number"
                  min="0"
                  value={rankTargets.fretMin}
                  onChange={(e) => setRankTargets((t) => ({ ...t, fretMin: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mb-4">
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Réacteur (détermine la vitesse — pas de seuil, tu choisis le composant)
                </label>
                <div className="flex gap-2">
                  <select
                    value={rankReacteurId}
                    onChange={(e) => setRankReacteurId(e.target.value)}
                    className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  >
                    <option value="">—</option>
                    {byCategory("reacteur").map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name} (vol. {fmtNum(r.volume)}, vit. {fmtNum(r.vitesse)})
                      </option>
                    ))}
                  </select>
                  <select
                    value={rankReacteurQty}
                    onChange={(e) => setRankReacteurQty(parseInt(e.target.value))}
                    className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  >
                    <option value={1}>1</option>
                    <option value={2}>2</option>
                  </select>
                </div>
              </div>
              <div>
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Optimiser pour
                </label>
                <select
                  value={rankObjective}
                  onChange={(e) => setRankObjective(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  {Object.entries(OBJECTIVE_LABELS).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <label className="flex items-center gap-2 text-xs mb-4" style={{ color: "var(--text-secondary)" }}>
              <input
                type="checkbox"
                checked={rankFixedInfra}
                onChange={(e) => setRankFixedInfra(e.target.checked)}
              />
              Je choisis moi-même l'infrastructure (sinon l'outil la choisit automatiquement)
            </label>

            {rankFixedInfra && (
              <div className="mb-4 max-w-xs">
                <select
                  value={rankInfraId}
                  onChange={(e) => setRankInfraId(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                >
                  <option value="">—</option>
                  {byCategory("infrastructure").map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name} (vol. {fmtNum(i.volume)})
                    </option>
                  ))}
                </select>
              </div>
            )}

            {rankedShips.status === "empty" && (
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                Composants insuffisants pour la conception (une infrastructure, une coque, un
                réacteur, une arme et le personnel).
              </p>
            )}

            {rankedShips.status === "noInfra" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Choisis une infrastructure dans la liste ci-dessus.
              </p>
            )}

            {rankedShips.status === "noReacteur" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Choisis un réacteur dans la liste ci-dessus.
              </p>
            )}

            {rankedShips.status === "none" && (
              <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                Aucune configuration disponible n'atteint ces seuils (essaie de réduire un
                seuil, d'ajouter des composants plus puissants, ou de ne pas fixer
                l'infrastructure).
              </p>
            )}

            {rankedShips.status === "found" && (
              <div className="rounded-xl overflow-hidden border border-white/5" style={{ border: "1px solid var(--border-strong)" }}>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                    <thead>
                      <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
                        <th className="text-left px-3 py-2 font-medium">#</th>
                        <th className="text-left px-3 py-2 font-medium">Infra / Coque / Arme / Bouclier</th>
                        <th className="text-right px-3 py-2 font-medium">Attaque</th>
                        <th className="text-right px-3 py-2 font-medium">Blindage</th>
                        <th className="text-right px-3 py-2 font-medium">Bouclier</th>
                        <th className="text-right px-3 py-2 font-medium">Vitesse</th>
                        <th className="text-right px-3 py-2 font-medium">Fret</th>
                        <th className="text-right px-3 py-2 font-medium">Coût</th>
                        <th className="text-right px-3 py-2 font-medium"><RatioLabel id="ratioCombat" align="right" /></th>
                        <th className="px-3 py-2"></th>
                      </tr>
                    </thead>
                    <tbody>
                      {rankedShips.list.map((r, i) => (
                        <tr
                          key={`${r.infra.id}-${r.coque.id}-${r.arme.id}-${r.bouclier ? r.bouclier.id : "none"}`}
                          style={{
                            background: i === 0 ? "rgba(79, 209, 197, 0.08)" : i % 2 === 0 ? "var(--bg-surface)" : "var(--bg-elevated)",
                            borderTop: "1px solid var(--border)",
                          }}
                        >
                          <td className="px-3 py-2 font-semibold" style={{ color: i === 0 ? "var(--accent)" : "var(--text-secondary)" }}>
                            {i + 1}
                          </td>
                          <td className="px-3 py-2" style={{ color: "var(--text-primary)" }}>
                            {r.infra.name} · {r.coque.name} ×{r.coqueQty} · {r.arme.name} ×{r.armeQty}
                            {r.bouclier ? ` · ${r.bouclier.name} ×${r.bouclierQty}` : ""}
                          </td>
                          <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-primary)" }}>
                            {fmtNum(r.attaque)}
                          </td>
                          <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-primary)" }}>
                            {fmtNum(r.blindage)}
                          </td>
                          <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-primary)" }}>
                            {fmtNum(r.pointsBouclier)}
                          </td>
                          <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "#8AB8D6" }}>
                            {fmtNum(r.vitesse)}
                          </td>
                          <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}>
                            {fmtNum(r.fret)}
                          </td>
                          <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--accent)" }}>
                            {fmtNum(r.valeurRessources)}
                          </td>
                          <td className="text-right px-3 py-2 font-semibold" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--accent)" }}>
                            {fmtNum(r.ratioCombat, 3)}
                          </td>
                          <td className="px-3 py-2">
                            <button
                              onClick={() => {
                                setBuild({
                                  infraId: r.infra.id,
                                  coqueId: r.coque.id,
                                  coqueQty: r.coqueQty,
                                  reacteurId: r.reacteur.id,
                                  reacteurQty: r.reacteurQty,
                                  armeId: r.arme.id,
                                  armeQty: r.armeQty,
                                  bouclierId: r.bouclier ? r.bouclier.id : "",
                                  bouclierQty: r.bouclierQty,
                                  piloteId: r.pilote.id,
                                  informaticienId: r.informaticien.id,
                                  technicienId: r.technicien.id,
                                });
                                setConceptionView("manuel");
                              }}
                              className="px-3 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap hover:opacity-90"
                              style={{ background: "var(--border-strong)", color: "var(--accent)", border: "1px solid var(--border-strong)" }}
                            >
                              Charger
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </section>
        )}

          </>
        )}

        {activeTab === "recyclage" && (() => {
          const fretUnitaire = parseFloat(recyclage.valeur) || 0;
          const fer = parseFloat(recycleFer) || 0;
          const cristal = parseFloat(recycleCristal) || 0;
          const ether = parseFloat(recycleEther) || 0;
          const totalRessources = fer + cristal + ether;

          const calculerRecyclage = () => {
            if (fretUnitaire <= 0) {
              setRecycleResult({ error: "Renseigne le fret d'un recycleur (valeur supérieure à 0)." });
              return;
            }
            if (totalRessources <= 0) {
              setRecycleResult({ error: "Renseigne au moins une quantité de fer, cristal ou éther." });
              return;
            }
            setRecycleResult({
              nbRecycleurs: Math.ceil(totalRessources / fretUnitaire),
              totalRessources,
              fretUnitaire,
            });
          };

          return (
            <>
              <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
                Calcule le nombre de recycleurs à envoyer pour rapatrier un stock de ressources,
                à partir du fret (capacité de transport) d'un seul recycleur.
              </p>

              <section
                className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
                style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
              >
                <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                  Fret du Recycleur II
                </h2>
                <ChampFret fret={recyclage} nom="Recycleur II" onChange={() => setRecycleResult(null)} />
              </section>

              <section
                className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
                style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
              >
                <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                  Ressources à recycler
                </h2>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 mb-5">
                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Fer
                    </label>
                    <input
                      type="number"
                      min="0"
                      value={recycleFer}
                      onChange={(e) => {
                        setRecycleFer(e.target.value);
                        setRecycleResult(null);
                      }}
                      className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Cristal
                    </label>
                    <input
                      type="number"
                      min="0"
                      value={recycleCristal}
                      onChange={(e) => {
                        setRecycleCristal(e.target.value);
                        setRecycleResult(null);
                      }}
                      className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Éther
                    </label>
                    <input
                      type="number"
                      min="0"
                      value={recycleEther}
                      onChange={(e) => {
                        setRecycleEther(e.target.value);
                        setRecycleResult(null);
                      }}
                      className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                </div>

                <button
                  onClick={calculerRecyclage}
                  className="flex items-center gap-2 px-4 py-2 rounded text-sm font-medium hover:opacity-90"
                  style={{ background: "var(--accent)", color: "var(--bg-base)" }}
                >
                  <Calculator size={16} />
                  Calculer
                </button>

                {recycleResult?.error && (
                  <p className="text-xs mt-4" style={{ color: "var(--state-warn)" }}>
                    {recycleResult.error}
                  </p>
                )}

                {recycleResult && !recycleResult.error && (
                  <div
                    className="grid grid-cols-2 sm:grid-cols-3 gap-4 text-xs rounded p-4 mt-5"
                    style={{ fontFamily: "'JetBrains Mono', monospace", background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                  >
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Total ressources</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(recycleResult.totalRessources)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Fret par recycleur</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(recycleResult.fretUnitaire)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Recycleurs à envoyer</p>
                      <p style={{ color: "var(--accent)", fontSize: 18, fontWeight: 700 }}>
                        {fmtNum(recycleResult.nbRecycleurs)}
                      </p>
                    </div>
                  </div>
                )}
              </section>
            </>
          );
        })()}

        {activeTab === "coffres" && (
          <>
            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20 mt-8"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                1. Ressources souhaitées
              </h2>
              <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                Saisis les quantités en millions. Par exemple, 1,5 correspond à 1 500 000 unités. Laisse vides les ressources inutiles.
              </p>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Fer souhaité (millions)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.000001"
                    aria-label="Fer souhaité (millions)"
                    value={coffreObjectifFer}
                    onChange={(e) => setCoffreObjectifFer(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Cristal souhaité (millions)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.000001"
                    aria-label="Cristal souhaité (millions)"
                    value={coffreObjectifCristal}
                    onChange={(e) => setCoffreObjectifCristal(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Éther souhaité (millions)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.000001"
                    aria-label="Éther souhaité (millions)"
                    value={coffreObjectifEther}
                    onChange={(e) => setCoffreObjectifEther(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
              </div>

              <div className="flex items-center gap-3 mt-4">
                <button
                  onClick={saveCoffreObjectif}
                  className="px-4 py-2 rounded-lg text-sm font-medium hover:opacity-90"
                  style={{ background: "var(--accent)", color: "var(--bg-base)" }}
                >
                  Enregistrer
                </button>
                <button
                  onClick={resetCoffreObjectif}
                  className="px-4 py-2 rounded-lg text-sm font-medium transition-opacity hover:opacity-90"
                  style={{ background: "var(--border-strong)", color: "var(--state-warn)", border: "1px solid var(--border-strong)" }}
                >
                  Réinitialiser
                </button>
                {coffreObjectifSavedAt && (
                  <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Enregistré à {new Date(coffreObjectifSavedAt).toLocaleTimeString()}
                  </span>
                )}
              </div>
            </section>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                2. Rendement par coffre
              </h2>

              <button type="button" disabled={lecture} onClick={scannerCoffres} className="rounded-lg px-4 py-2 mb-2" style={{background:"var(--accent)", color:"var(--on-accent)"}}>Scanner</button>
              <p role="status" className="text-sm mb-4">{messageScan}</p>


              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {typesCoffres.map((c) => {
                  const isBase = c.key === "h1";
                  const computed = {
                    fer: c.gains?.[0] ?? ((parseFloat(coffreValues.fer) || 0) * c.multiplier),
                    cristal: c.gains?.[1] ?? ((parseFloat(coffreValues.cristal) || 0) * c.multiplier),
                    ether: c.gains?.[2] ?? ((parseFloat(coffreValues.ether) || 0) * c.multiplier),
                  };
                  return (
                    <div
                      key={c.key}
                      className="rounded-xl p-4"
                      style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                    >
                      <div className="flex items-center justify-between mb-3">
                        <p className="text-xs font-semibold" style={{ color: "var(--accent)" }}>
                          {c.label}
                        </p>
                        <span
                          title="Valeur en échos — fixe, non modifiable"
                          className="px-2 py-0.5 rounded text-[11px] font-semibold"
                          style={{ background: "rgba(138, 184, 214, 0.12)", color: "#8AB8D6", fontFamily: "'JetBrains Mono', monospace" }}
                        >
                          {c.echo} échos
                        </span>
                      </div>
                      <div className="grid grid-cols-3 gap-2">
                        <div>
                          <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                            Fer
                          </label>
                          {isBase ? (
                            <input
                              type="number"
                              min="0"
                              value={coffreValues.fer}
                              onChange={(e) => updateCoffreField("fer", e.target.value)}
                              className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                              style={inputStyle}
                            />
                          ) : (
                            <p
                              className="px-3 py-2 rounded-lg text-sm"
                              style={{ ...inputStyle, color: "var(--text-secondary)", fontFamily: "'JetBrains Mono', monospace" }}
                            >
                              {fmtNum(computed.fer)}
                            </p>
                          )}
                        </div>
                        <div>
                          <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                            Cristal
                          </label>
                          {isBase ? (
                            <input
                              type="number"
                              min="0"
                              value={coffreValues.cristal}
                              onChange={(e) => updateCoffreField("cristal", e.target.value)}
                              className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                              style={inputStyle}
                            />
                          ) : (
                            <p
                              className="px-3 py-2 rounded-lg text-sm"
                              style={{ ...inputStyle, color: "var(--text-secondary)", fontFamily: "'JetBrains Mono', monospace" }}
                            >
                              {fmtNum(computed.cristal)}
                            </p>
                          )}
                        </div>
                        <div>
                          <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                            Éther
                          </label>
                          {isBase ? (
                            <input
                              type="number"
                              min="0"
                              value={coffreValues.ether}
                              onChange={(e) => updateCoffreField("ether", e.target.value)}
                              className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                              style={inputStyle}
                            />
                          ) : (
                            <p
                              className="px-3 py-2 rounded-lg text-sm"
                              style={{ ...inputStyle, color: "var(--text-secondary)", fontFamily: "'JetBrains Mono', monospace" }}
                            >
                              {fmtNum(computed.ether)}
                            </p>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                3. Mes données
              </h2>
              <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                Saisis tes stocks en millions. Par exemple, 1,5 correspond à 1 500 000 unités.
                Le scan met à jour tes coffres et tes échos en conservant ta saisie.
              </p>

              <p className="text-[11px] uppercase tracking-wide mb-2" style={{ color: "var(--text-muted)" }}>
                Ressources déjà en stock
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-5">
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Fer en stock (millions)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.000001"
                    aria-label="Fer en stock (millions)"
                    value={coffreStockFer}
                    onChange={(e) => setCoffreStockFer(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Cristal en stock (millions)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.000001"
                    aria-label="Cristal en stock (millions)"
                    value={coffreStockCristal}
                    onChange={(e) => setCoffreStockCristal(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Éther en stock (millions)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="0.000001"
                    aria-label="Éther en stock (millions)"
                    value={coffreStockEther}
                    onChange={(e) => setCoffreStockEther(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
              </div>

              <p className="text-[11px] uppercase tracking-wide mb-2" style={{ color: "var(--text-muted)" }}>
                Coffres déjà en main (non ouverts)
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-5">
                {typesCoffres.map((t) => (
                  <div key={t.key}>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      {t.label}
                    </label>
                    <input
                      type="number"
                      min="0"
                      value={coffreInventaire[t.key]}
                      onChange={(e) => updateCoffreInventaire(t.key, e.target.value)}
                      className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                ))}
              </div>
              <p className="text-[11px] mb-5" style={{ color: "var(--text-muted)" }}>
                {quotasOuverture
                  ? `Ouvertures restantes au dernier scan : 6 h — ${quotasOuverture[6]} ; 24 h — ${quotasOuverture[24]}.`
                  : `Coffres en stock : ${QUOTAS_COFFRES[6]} ouvertures de 6 h et ${QUOTAS_COFFRES[24]} de 24 h par jour. Scanne pour déduire les ouvertures déjà effectuées.`}
              </p>

              <p className="text-[11px] uppercase tracking-wide mb-2" style={{ color: "var(--text-muted)" }}>
                Échos disponibles
              </p>
              <div className="max-w-xs mb-4">
                <input
                  type="number"
                  min="0"
                  value={coffreEchosDisponibles}
                  onChange={(e) => setCoffreEchosDisponibles(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>

              <div className="flex items-center gap-3">
                <button
                  onClick={saveCoffreMesDonnees}
                  className="px-4 py-2 rounded-lg text-sm font-medium hover:opacity-90"
                  style={{ background: "var(--accent)", color: "var(--bg-base)" }}
                >
                  Enregistrer
                </button>
                <button
                  onClick={resetCoffreMesDonnees}
                  className="px-4 py-2 rounded-lg text-sm font-medium transition-opacity hover:opacity-90"
                  style={{ background: "var(--border-strong)", color: "var(--state-warn)", border: "1px solid var(--border-strong)" }}
                >
                  Réinitialiser
                </button>
                {coffreMesDonneesSavedAt && (
                  <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Enregistré à {new Date(coffreMesDonneesSavedAt).toLocaleTimeString()}
                  </span>
                )}
              </div>
            </section>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                4. Résultat
              </h2>

              <PlanCoffres
                objectifs={[coffreObjectifFer, coffreObjectifCristal, coffreObjectifEther].map(enUnites)}
                stocks={[coffreStockFer, coffreStockCristal, coffreStockEther].map(enUnites)}
                inventaire={coffreInventaire} echos={coffreEchosDisponibles}
                quotas={quotasOuverture ?? QUOTAS_COFFRES}
                types={typesCoffres} base={coffreValues}
              />
            </section>
          </>
        )}

        {activeTab === "fretpillier" && (
          <>
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Scanne ou saisis le fret du Grand Transporteur, puis la quantité de chaque ressource à
              transporter depuis le pilier.
            </p>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                Fret du Grand Transporteur
              </h2>
              <ChampFret fret={transport} nom="Grand Transporteur" />
            </section>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                Ressources du pilier
              </h2>
              <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                Remplis une, deux ou les trois ressources selon ce que le pilier propose.
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Fer
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={pillierFer}
                    onChange={(e) => setPillierFer(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Cristal
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={pillierCristal}
                    onChange={(e) => setPillierCristal(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Éther
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={pillierEther}
                    onChange={(e) => setPillierEther(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
              </div>

              <div className="flex items-center gap-6 mt-5">
                <label className="flex items-center gap-2 text-xs" style={{ color: "var(--text-secondary)" }}>
                  <input
                    type="checkbox"
                    checked={pillierCible === "ia"}
                    onChange={() => setPillierCible(pillierCible === "ia" ? "" : "ia")}
                  />
                  IA (75% pillable)
                </label>
                <label className="flex items-center gap-2 text-xs" style={{ color: "var(--text-secondary)" }}>
                  <input
                    type="checkbox"
                    checked={pillierCible === "joueurs"}
                    onChange={() => setPillierCible(pillierCible === "joueurs" ? "" : "joueurs")}
                  />
                  Joueurs (50% pillable)
                </label>
              </div>

              {!pillierCible && (
                <p className="text-xs mt-4" style={{ color: "var(--text-muted)" }}>
                  Coche "IA" ou "Joueurs" pour voir la part réellement pillable de chaque ressource.
                </p>
              )}

              {pillierCible && (() => {
                const taux = PILLIER_TAUX[pillierCible];
                const pillableFer = (parseFloat(pillierFer) || 0) * taux;
                const pillableCristal = (parseFloat(pillierCristal) || 0) * taux;
                const pillableEther = (parseFloat(pillierEther) || 0) * taux;
                const totalPillable = pillableFer + pillableCristal + pillableEther;
                const fretUnitaire = parseFloat(transport.valeur) || 0;
                const nbCargos = fretUnitaire > 0 ? Math.ceil(totalPillable / fretUnitaire) : null;

                return (
                  <div
                    className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-xs rounded p-4 mt-4"
                    style={{ fontFamily: "'JetBrains Mono', monospace", background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                  >
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Fer pillable</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(pillableFer)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Cristal pillable</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(pillableCristal)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Éther pillable</p>
                      <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(pillableEther)}</p>
                    </div>
                    <div>
                      <p style={{ color: "var(--text-muted)" }}>Total (fer+cristal+éther)</p>
                      <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>{fmtNum(totalPillable)}</p>
                    </div>
                    <div className="col-span-2 sm:col-span-4" style={{ borderTop: "1px solid var(--border)", paddingTop: 12 }}>
                      <p style={{ color: "var(--text-muted)" }}>Transporteurs nécessaires</p>
                      {fretUnitaire > 0 ? (
                        <p style={{ color: "var(--accent)", fontSize: 18, fontWeight: 700 }}>{fmtNum(nbCargos)}</p>
                      ) : (
                        <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                          Renseigne le fret du Grand Transporteur ci-dessus pour voir le nombre de transporteurs nécessaires.
                        </p>
                      )}
                    </div>
                  </div>
                );
              })()}
            </section>
          </>
        )}

        {activeTab === "coord-joueurs" && <PlayerCoordinates />}
    </div>
  );
}
