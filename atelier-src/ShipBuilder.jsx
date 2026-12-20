import { useState, useMemo, useEffect, useRef } from "react";
import {
  Trash2,
  Plus,
  Anchor,
  Sparkles,
  AlertTriangle,
  Rocket,
  BarChart3,
  Zap,
  Swords,
  Library,
  Ship,
  Pencil,
  X,
  Recycle,
  Calculator,
  Package,
  Truck,
  MapPin,
} from "lucide-react";
import PlayerCoordinates from "./PlayerCoordinates";

const TAB_ICONS = {
  rocket: Rocket,
  "bar-chart-3": BarChart3,
  zap: Zap,
  swords: Swords,
  library: Library,
  ship: Ship,
  recycle: Recycle,
  package: Package,
  truck: Truck,
  "map-pin": MapPin,
};
import {
  weightedCost,
  combinationsOfIndices,
  paretoFilterCandidates,
  bestVertexForTypeSet,
  runDilutionSimulation,
  runFleetBattleSimulation,
  evaluateFleetVsEnemy,
} from "./lib/combatEngine";
import {
  CATEGORIES,
  inputStyle,
  PERSONNEL_TYPES,
  emptyForm,
  TABS,
  emptyDefenseForm,
  SEED_DEFENSES,
  SEED_LIBRARY_FULL,
} from "./data/gameData";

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
const COFFRE_TYPES = [
  { key: "h1", label: "Coffre 1h", echo: 2, multiplier: 1 },
  { key: "h6", label: "Coffre 6h", echo: 8, multiplier: 6 },
  { key: "h12", label: "Coffre 12h", echo: 15, multiplier: 12 },
  { key: "h24", label: "Coffre 24h", echo: 30, multiplier: 24 },
];

// Cherche, parmi les coffres déjà possédés (comptés en "unités de coffre 1h" :
// 1/6/12/24), la combinaison qui couvre `targetUnits` avec le MOINS de
// surplus gaspillé — pas forcément en commençant par les plus gros coffres.
// Exemple : viser 7 avec 24h et 6h possédés → 2×6h (surplus 5) bat 1×24h
// (surplus 17), même si le 24h suffit en un seul coffre.
// Retourne null si l'espace de recherche est trop grand (sécurité perf) ;
// l'appelant retombe alors sur un algorithme glouton simple.
const bestOwnedChestCombination = (targetUnits, owned) => {
  const maxN24 = Math.min(owned.h24, Math.ceil(targetUnits / 24) + 1);
  const maxN12 = Math.min(owned.h12, Math.ceil(targetUnits / 12) + 1);
  const maxN6 = Math.min(owned.h6, Math.ceil(targetUnits / 6) + 1);

  if ((maxN24 + 1) * (maxN12 + 1) * (maxN6 + 1) > 300000) return null;

  let best = null;
  for (let n24 = 0; n24 <= maxN24; n24++) {
    const rest24 = targetUnits - n24 * 24;
    for (let n12 = 0; n12 <= maxN12; n12++) {
      const rest12 = rest24 - n12 * 12;
      for (let n6 = 0; n6 <= maxN6; n6++) {
        const rest6 = rest12 - n6 * 6;
        const n1 = Math.min(owned.h1, Math.max(0, rest6));
        const total = n24 * 24 + n12 * 12 + n6 * 6 + n1;
        if (total < targetUnits) continue;
        const overshoot = total - targetUnits;
        const nbCoffresUtilises = n1 + n6 + n12 + n24;
        if (
          !best ||
          overshoot < best.overshoot ||
          (overshoot === best.overshoot && nbCoffresUtilises < best.nbCoffresUtilises)
        ) {
          best = { h1: n1, h6: n6, h12: n12, h24: n24, overshoot, nbCoffresUtilises };
        }
      }
    }
  }
  return best;
};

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

// Exception délibérée au plafond de 800 lignes : ce composant est la migration
// telle quelle de l'artefact React d'origine (concepteur-vaisseau-aleryos_2.jsx,
// ~5200 lignes) vers cette appli déployable. Le moteur de combat et les données
// de jeu ont déjà été extraits (./lib/combatEngine, ./data/gameData) ; découper
// davantage l'UI (5 onglets à état partagé) est un chantier de refactor séparé.
export default function ShipBuilder({ activeTab }) {

  const [library, setLibrary] = useState([]);
  const [loaded, setLoaded] = useState(false);

  // --- Boosts technologiques (globaux, s'appliquent partout dans l'outil) ---
  const [boostAttaque, setBoostAttaque] = useState("");
  const [boostDefAttaque, setBoostDefAttaque] = useState("");
  const [boostDefStructure, setBoostDefStructure] = useState("");
  const [boostDefBouclier, setBoostDefBouclier] = useState("");
  const [remiseConstruction, setRemiseConstruction] = useState("");
  const [boostBlindage, setBoostBlindage] = useState("");
  const [boostBouclier, setBoostBouclier] = useState("");
  const [boostVitesse, setBoostVitesse] = useState("");
  const [boostsSavedAt, setBoostsSavedAt] = useState(null);

  useEffect(() => {
    try {
      const raw = localStorage.getItem("tech-boosts");
      if (raw) {
        const parsed = JSON.parse(raw);
        setBoostAttaque(parsed.boostAttaque ?? "");
        setBoostDefAttaque(parsed.boostDefAttaque ?? "");
        setBoostDefStructure(parsed.boostDefStructure ?? "");
        setBoostDefBouclier(parsed.boostDefBouclier ?? "");
        setRemiseConstruction(parsed.remiseConstruction ?? "");
        setBoostBlindage(parsed.boostBlindage ?? "");
        setBoostBouclier(parsed.boostBouclier ?? "");
        setBoostVitesse(parsed.boostVitesse ?? "");
      }
    } catch (err) {
      // pas de boosts sauvegardés encore
    }
  }, []);

  const saveBoosts = () => {
    try {
      localStorage.setItem(
        "tech-boosts",
        JSON.stringify({ boostAttaque, boostBlindage, boostBouclier, boostVitesse,
          boostDefAttaque, boostDefStructure, boostDefBouclier, remiseConstruction })
      );
      setBoostsSavedAt(Date.now());
    } catch (err) {
      // stockage indisponible (mode privé, quota...) — on ignore silencieusement
    }
  };

  // Bibliothèque avec les boosts technologiques appliqués (attaque, blindage,
  // bouclier, vitesse) — le coût en ressources n'est jamais boosté, seules les
  // performances le sont. Tout le reste de l'outil lit cette version via
  // byCategory/findById, donc les boosts s'appliquent automatiquement partout.
  const boostedLibrary = useMemo(() => {
    const fA = 1 + (parseFloat(boostAttaque) || 0) / 100;
    const fB = 1 + (parseFloat(boostBlindage) || 0) / 100;
    const fS = 1 + (parseFloat(boostBouclier) || 0) / 100;
    const fV = 1 + (parseFloat(boostVitesse) || 0) / 100;
    return library.map((item) => {
      if (item.category === "arme" && item.attaque !== null) {
        return { ...item, attaque: item.attaque * fA };
      }
      if (item.category === "coque" && item.blindage !== null) {
        return { ...item, blindage: item.blindage * fB };
      }
      if (item.category === "bouclier" && item.pointsBouclier !== null) {
        return { ...item, pointsBouclier: item.pointsBouclier * fS };
      }
      if (item.category === "reacteur" && item.vitesse !== null) {
        return { ...item, vitesse: item.vitesse * fV };
      }
      return item;
    });
  }, [library, boostAttaque, boostBlindage, boostBouclier, boostVitesse]);

  const [saveError, setSaveError] = useState("");
  const [importError, setImportError] = useState("");
  const [importSuccess, setImportSuccess] = useState("");
  const importInputRef = useRef(null);
  const [form, setForm] = useState(emptyForm);
  const [error, setError] = useState("");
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
  const [manualSaveName, setManualSaveName] = useState("");
  const [optSaveName, setOptSaveName] = useState("");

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
  const [budgetSaveName, setBudgetSaveName] = useState("");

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
  const [recyclerFret, setRecyclerFret] = useState("");
  const [recycleFer, setRecycleFer] = useState("");
  const [recycleCristal, setRecycleCristal] = useState("");
  const [recycleEther, setRecycleEther] = useState("");
  const [recycleResult, setRecycleResult] = useState(null);

  // --- Calculateur coffre ressource : seul le coffre 1h se remplit, les autres
  // durées (6h/12h/24h) sont dérivées en multipliant par la durée. ---
  const [coffreValues, setCoffreValues] = useState({ fer: "", cristal: "", ether: "" });
  const [coffresSavedAt, setCoffresSavedAt] = useState(null);

  useEffect(() => {
    try {
      const raw = localStorage.getItem("coffre-config");
      if (raw) {
        const parsed = JSON.parse(raw);
        // Migration : l'ancien format stockait une valeur par durée (h1/h6/h12/h24) ;
        // seul h1 reste pertinent désormais, les autres durées sont calculées.
        const base = parsed.h1 ?? parsed;
        setCoffreValues((prev) => ({ ...prev, ...base }));
      }
    } catch (err) {
      // pas de configuration de coffres sauvegardée encore
    }
  }, []);

  const updateCoffreField = (field, value) => {
    setCoffreValues((prev) => ({ ...prev, [field]: value }));
  };

  const saveCoffreValues = () => {
    try {
      localStorage.setItem("coffre-config", JSON.stringify(coffreValues));
      setCoffresSavedAt(Date.now());
    } catch (errSave) {
      // stockage indisponible (mode privé, quota...) — on ignore silencieusement
    }
  };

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
        setCoffreObjectifFer(parsed.fer ?? "");
        setCoffreObjectifCristal(parsed.cristal ?? "");
        setCoffreObjectifEther(parsed.ether ?? "");
      }
    } catch (err) {
      // pas de ressources souhaitées sauvegardées encore
    }
  }, []);

  const saveCoffreObjectif = () => {
    try {
      localStorage.setItem(
        "coffre-objectif-config",
        JSON.stringify({ fer: coffreObjectifFer, cristal: coffreObjectifCristal, ether: coffreObjectifEther })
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

  // Mes données : ce que je possède déjà (ressources brutes, coffres, échos).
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
        setCoffreStockFer(parsed.stockFer ?? "");
        setCoffreStockCristal(parsed.stockCristal ?? "");
        setCoffreStockEther(parsed.stockEther ?? "");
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
          stockFer: coffreStockFer,
          stockCristal: coffreStockCristal,
          stockEther: coffreStockEther,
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

  // Limite de jeu : un joueur ne peut ouvrir que 10 coffres 24h par jour.
  // Cette limite est partagée entre toutes les ressources (un coffre 24h
  // utilisé pour du fer n'est plus disponible pour le cristal ou l'éther).
  const COFFRE_24H_CAP_JOUR = 10;

  // Plan unifié : à partir du rendement par coffre (1), des ressources
  // souhaitées (2) et de mes données (3), détermine pour chaque ressource si
  // le stock + mes coffres déjà possédés (utilisés en priorité, des plus gros
  // aux plus petits) + des coffres achetés avec mes échos suffisent, et
  // retourne soit le plan complet (coffres à utiliser/acheter, échos
  // dépensés), soit ce qu'il manque et le coût en échos pour combler le
  // manque.
  const coffrePlanResultat = useMemo(() => {
    const objectifs = {
      fer: parseFloat(coffreObjectifFer) || 0,
      cristal: parseFloat(coffreObjectifCristal) || 0,
      ether: parseFloat(coffreObjectifEther) || 0,
    };
    const specified = ["fer", "cristal", "ether"].filter((r) => objectifs[r] > 0);
    if (specified.length === 0) return null;

    const stock = {
      fer: parseFloat(coffreStockFer) || 0,
      cristal: parseFloat(coffreStockCristal) || 0,
      ether: parseFloat(coffreStockEther) || 0,
    };
    const ownedLeft = {
      h1: parseFloat(coffreInventaire.h1) || 0,
      h6: parseFloat(coffreInventaire.h6) || 0,
      h12: parseFloat(coffreInventaire.h12) || 0,
      h24: parseFloat(coffreInventaire.h24) || 0,
    };
    let echosLeft = parseFloat(coffreEchosDisponibles) || 0;
    let usedToday24h = 0;

    const perChest = {};
    COFFRE_TYPES.forEach((t) => {
      perChest[t.key] = {
        fer: (parseFloat(coffreValues.fer) || 0) * t.multiplier,
        cristal: (parseFloat(coffreValues.cristal) || 0) * t.multiplier,
        ether: (parseFloat(coffreValues.ether) || 0) * t.multiplier,
      };
    });

    // Du plus "dense" au moins dense : limite le nombre de coffres à manipuler
    // et respecte le plafond quotidien des 24h en les consommant en premier.
    const ORDER = ["h24", "h12", "h6", "h1"];
    const LABELS = { h1: "Coffre 1h", h6: "Coffre 6h", h12: "Coffre 12h", h24: "Coffre 24h" };

    const resultatParRessource = {};

    specified.forEach((r) => {
      let besoin = Math.max(0, objectifs[r] - stock[r]);
      const utilisationCoffresPossedes = [];
      const achats = [];

      if (besoin > 0) {
        const baseR = perChest.h1[r];
        const dispoH24 = Math.max(0, Math.min(ownedLeft.h24, COFFRE_24H_CAP_JOUR - usedToday24h));
        const dispo = { h1: ownedLeft.h1, h6: ownedLeft.h6, h12: ownedLeft.h12, h24: dispoH24 };
        const totalDispoUnits = dispo.h1 + dispo.h6 * 6 + dispo.h12 * 12 + dispo.h24 * 24;

        if (baseR > 0 && totalDispoUnits * baseR < besoin) {
          // Même en utilisant TOUS les coffres possédés, on n'atteint pas
          // l'objectif : pas de choix à optimiser, on prend tout.
          ORDER.forEach((key) => {
            if (dispo[key] <= 0) return;
            ownedLeft[key] -= dispo[key];
            if (key === "h24") usedToday24h += dispo[key];
            besoin = Math.max(0, besoin - dispo[key] * perChest[key][r]);
            utilisationCoffresPossedes.push({ key, label: LABELS[key], qty: dispo[key] });
          });
        } else if (baseR > 0) {
          // Les coffres possédés suffisent : on cherche la combinaison qui
          // couvre l'objectif avec le MOINS de surplus gaspillé (pas
          // systématiquement les plus gros coffres en premier).
          const targetUnits = Math.ceil(besoin / baseR);
          const combo = bestOwnedChestCombination(targetUnits, dispo);
          if (combo) {
            ORDER.forEach((key) => {
              const used = combo[key];
              if (used <= 0) return;
              ownedLeft[key] -= used;
              if (key === "h24") usedToday24h += used;
              utilisationCoffresPossedes.push({ key, label: LABELS[key], qty: used });
            });
            besoin = 0;
          } else {
            // Espace de recherche trop grand (stocks possédés énormes) :
            // repli sur l'algorithme simple du plus gros au plus petit.
            for (const key of ORDER) {
              if (besoin <= 0) break;
              const rendement = perChest[key][r];
              if (rendement <= 0 || dispo[key] <= 0) continue;
              const chestsNeeded = Math.ceil(besoin / rendement);
              const used = Math.min(dispo[key], chestsNeeded);
              if (used <= 0) continue;
              ownedLeft[key] -= used;
              if (key === "h24") usedToday24h += used;
              besoin = Math.max(0, besoin - used * rendement);
              utilisationCoffresPossedes.push({ key, label: LABELS[key], qty: used });
            }
          }
        }
      }

      if (besoin > 0) {
        for (const key of ORDER) {
          if (besoin <= 0) break;
          const t = COFFRE_TYPES.find((x) => x.key === key);
          const rendement = perChest[key][r];
          if (rendement <= 0) continue;
          let maxAchetable = Math.floor(echosLeft / t.echo);
          if (key === "h24") maxAchetable = Math.min(maxAchetable, COFFRE_24H_CAP_JOUR - usedToday24h);
          if (maxAchetable <= 0) continue;
          const chestsNeeded = Math.ceil(besoin / rendement);
          const acheter = Math.min(maxAchetable, chestsNeeded);
          if (acheter <= 0) continue;
          echosLeft -= acheter * t.echo;
          if (key === "h24") usedToday24h += acheter;
          besoin = Math.max(0, besoin - acheter * rendement);
          achats.push({ key, label: LABELS[key], qty: acheter, coutEchos: acheter * t.echo });
        }
      }

      let echosSupplementairesRequis = null;
      let dureeRecommandee = null;
      if (besoin > 0) {
        const meilleur = COFFRE_TYPES.reduce(
          (best, t) => {
            const ratio = perChest[t.key][r] / t.echo;
            return ratio > best.ratio ? { t, ratio } : best;
          },
          { t: null, ratio: -1 }
        );
        if (meilleur.t && meilleur.ratio > 0) {
          const chestsSupp = Math.ceil(besoin / perChest[meilleur.t.key][r]);
          echosSupplementairesRequis = chestsSupp * meilleur.t.echo;
          dureeRecommandee = meilleur.t.label;
        }
      }

      resultatParRessource[r] = {
        ressource: r,
        objectif: objectifs[r],
        stock: stock[r],
        utilisationCoffresPossedes,
        achats,
        manquant: besoin,
        echosSupplementairesRequis,
        dureeRecommandee,
      };
    });

    const totalEchosDepenses = specified.reduce(
      (sum, r) => sum + resultatParRessource[r].achats.reduce((s, a) => s + a.coutEchos, 0),
      0
    );
    const succes = specified.every((r) => resultatParRessource[r].manquant <= 0);

    return { specified, resultatParRessource, totalEchosDepenses, succes, echosRestants: echosLeft, usedToday24h };
  }, [
    coffreObjectifFer, coffreObjectifCristal, coffreObjectifEther,
    coffreStockFer, coffreStockCristal, coffreStockEther,
    coffreInventaire, coffreEchosDisponibles,
    coffreValues,
  ]);

  // --- Calculateur fret pillier : fret d'un Cargo + quantité par ressource ---
  const [cargoFret, setCargoFret] = useState("");
  const [cargoFretSavedAt, setCargoFretSavedAt] = useState(null);
  const [pillierFer, setPillierFer] = useState("");
  const [pillierCristal, setPillierCristal] = useState("");
  const [pillierEther, setPillierEther] = useState("");
  // "" (aucune) | "ia" | "joueurs" — mutuellement exclusif.
  const [pillierCible, setPillierCible] = useState("");

  useEffect(() => {
    try {
      const raw = localStorage.getItem("cargo-fret-config");
      if (raw) {
        const parsed = JSON.parse(raw);
        setCargoFret(parsed.cargoFret ?? "");
      }
    } catch (err) {
      // pas de fret de cargo sauvegardé encore
    }
  }, []);

  const saveCargoFret = () => {
    try {
      localStorage.setItem("cargo-fret-config", JSON.stringify({ cargoFret }));
      setCargoFretSavedAt(Date.now());
    } catch (err) {
      // stockage indisponible (mode privé, quota...) — on ignore silencieusement
    }
  };

  const PILLIER_TAUX = { ia: 0.75, joueurs: 0.5 };

  const [expeditionCap, setExpeditionCap] = useState("");
  const [expeditionCapLoaded, setExpeditionCapLoaded] = useState(false);
  const [minAttaque, setMinAttaque] = useState("");
  const [minAttaquePerShip, setMinAttaquePerShip] = useState("");
  const [minBouclierSeuil, setMinBouclierSeuil] = useState("");
  const [minBlindage, setMinBlindage] = useState("");
  const [seuilsLoaded, setSeuilsLoaded] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const result = await window.storage.get("expedition-cap", false);
        if (result && result.value) {
          setExpeditionCap(result.value);
        }
      } catch (err) {
        // pas de plafond sauvegardé encore
      } finally {
        setExpeditionCapLoaded(true);
      }
    })();
  }, []);

  useEffect(() => {
    if (!expeditionCapLoaded) return;
    (async () => {
      try {
        await window.storage.set("expedition-cap", expeditionCap, false);
      } catch (err) {
        // silencieux : le plafond n'est pas critique s'il ne se sauvegarde pas
      }
    })();
  }, [expeditionCap, expeditionCapLoaded]);

  useEffect(() => {
    (async () => {
      try {
        const result = await window.storage.get("expedition-seuils", false);
        if (result && result.value) {
          const parsed = JSON.parse(result.value);
          setMinAttaque(parsed.minAttaque ?? "");
          setMinAttaquePerShip(parsed.minAttaquePerShip ?? "");
          setMinBouclierSeuil(parsed.minBouclierSeuil ?? "");
          setMinBlindage(parsed.minBlindage ?? "");
        }
      } catch (err) {
        // pas de seuils sauvegardés encore
      } finally {
        setSeuilsLoaded(true);
      }
    })();
  }, []);

  useEffect(() => {
    if (!seuilsLoaded) return;
    (async () => {
      try {
        await window.storage.set(
          "expedition-seuils",
          JSON.stringify({ minAttaque, minAttaquePerShip, minBouclierSeuil, minBlindage }),
          false
        );
      } catch (err) {
        // silencieux
      }
    })();
  }, [minAttaque, minAttaquePerShip, minBouclierSeuil, minBlindage, seuilsLoaded]);

  const [savedExpeditions, setSavedExpeditions] = useState([]);
  const [savedExpeditionsLoaded, setSavedExpeditionsLoaded] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const result = await window.storage.get("expedition-saved-fleets", false);
        if (result && result.value) {
          setSavedExpeditions(JSON.parse(result.value));
        }
      } catch (err) {
        // rien de sauvegardé encore
      } finally {
        setSavedExpeditionsLoaded(true);
      }
    })();
  }, []);

  useEffect(() => {
    if (!savedExpeditionsLoaded) return;
    (async () => {
      try {
        await window.storage.set(
          "expedition-saved-fleets",
          JSON.stringify(savedExpeditions),
          false
        );
      } catch (err) {
        // silencieux
      }
    })();
  }, [savedExpeditions, savedExpeditionsLoaded]);

  const saveMultiFleet = () => {
    if (!generatedMultiFleet) return;
    setSavedExpeditions((prev) => [
      ...prev,
      {
        id: Date.now(),
        gainVise: expeditionCap,
        types: generatedMultiFleet.types.map((t) => ({
          infraName: t.infra.name,
          coqueName: t.coque.name,
          coqueQty: t.coqueQty,
          reacteurName: t.reacteur.name,
          armeName: t.arme.name,
          armeQty: t.armeQty,
          bouclierName: t.bouclier.name,
          bouclierQty: t.bouclierQty,
          attaque: t.attaque,
          pointsBouclier: t.pointsBouclier,
          blindage: t.blindage,
          fret: t.fret,
          valeurRessources: t.valeurRessources,
          fer: t.fer,
          cristal: t.cristal,
          ether: t.ether,
          qty: t.qty,
        })),
        totals: generatedMultiFleet.totals,
      },
    ]);
  };

  const removeSavedExpedition = (id) => {
    setSavedExpeditions((prev) => prev.filter((s) => s.id !== id));
  };

  // Charger la bibliothèque sauvegardée au démarrage
  useEffect(() => {
    try {
      const raw = localStorage.getItem("ship-library");
      if (raw) {
        const parsed = JSON.parse(raw);
        setLibrary(parsed.length ? parsed : SEED_LIBRARY_FULL);
      } else {
        setLibrary(SEED_LIBRARY_FULL);
      }
    } catch (err) {
      setLibrary(SEED_LIBRARY_FULL);
    } finally {
      setLoaded(true);
    }
  }, []);

  // Sauvegarder à chaque changement (une fois le chargement initial terminé)
  useEffect(() => {
    if (!loaded) return;
    try {
      localStorage.setItem("ship-library", JSON.stringify(library));
      setSaveError("");
    } catch (err) {
      setSaveError("La sauvegarde a échoué. Tes modifications ne sont pas persistées.");
    }
  }, [library, loaded]);

  const exportLibrary = () => {
    try {
      const dataStr = JSON.stringify(library, null, 2);
      const blob = new Blob([dataStr], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const date = new Date().toISOString().slice(0, 10);
      a.download = `bibliotheque-composants-aleryos-${date}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch (err) {
      setImportError("L'export a échoué.");
    }
  };

  const triggerImport = () => {
    setImportError("");
    setImportSuccess("");
    if (importInputRef.current) importInputRef.current.click();
  };

  const handleImportFile = (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (event) => {
      try {
        const parsed = JSON.parse(event.target.result);
        if (!Array.isArray(parsed)) {
          setImportError("Le fichier ne contient pas une bibliothèque valide (tableau attendu).");
          return;
        }
        setLibrary(parsed);
        setImportError("");
        setImportSuccess(`Bibliothèque importée : ${parsed.length} composant(s). Elle remplace l'ancienne.`);
      } catch (err) {
        setImportError("Le fichier n'est pas un JSON valide.");
      }
    };
    reader.readAsText(file);
    e.target.value = "";
  };

  // --- Analyse des défenses ---
  const [defenses, setDefenses] = useState([]);
  const [enemyDamagePerRound, setEnemyDamagePerRound] = useState("");
  const [enemyShotsPerRound, setEnemyShotsPerRound] = useState("");
  const [simComposition, setSimComposition] = useState([]);
  const [simRowDefenseId, setSimRowDefenseId] = useState("");
  const [simRowQty, setSimRowQty] = useState("");
  const [simResults, setSimResults] = useState(null);
  const [simRunning, setSimRunning] = useState(false);
  const [defensesLoaded, setDefensesLoaded] = useState(false);
  const [defensesSaveError, setDefensesSaveError] = useState("");
  const [defenseForm, setDefenseForm] = useState(emptyDefenseForm);
  const [defenseError, setDefenseError] = useState("");

  // Recalcule/complète les champs dérivés (notamment ratioSurvie, ajouté après coup)
  // pour les défenses sauvegardées avant l'introduction de ce champ.
  const migrateDefense = (d) => {
    const cost = typeof d.cost === "number" ? d.cost : weightedCost(d.fer, d.cristal, d.ether);
    return {
      ...d,
      cost,
      ratioAttaque: typeof d.ratioAttaque === "number" ? d.ratioAttaque : cost > 0 ? d.attaque / cost : 0,
      ratioStructure: typeof d.ratioStructure === "number" ? d.ratioStructure : cost > 0 ? d.structure / cost : 0,
      ratioBouclier: typeof d.ratioBouclier === "number" ? d.ratioBouclier : cost > 0 ? d.bouclier / cost : 0,
      ratioSurvie:
        typeof d.ratioSurvie === "number" ? d.ratioSurvie : cost > 0 ? (d.structure + d.bouclier) / cost : 0,
      ratioGlobal:
        typeof d.ratioGlobal === "number"
          ? d.ratioGlobal
          : cost > 0
          ? (d.attaque + d.structure + d.bouclier) / cost
          : 0,
      cadence: typeof d.cadence === "number" && d.cadence > 0 ? d.cadence : 1,
      cBou: d.cBou ?? null,
      cCoq: d.cCoq ?? null,
      couv: d.couv ?? null,
    };
  };

  useEffect(() => {
    (async () => {
      try {
        const result = await window.storage.get("defense-library", false);
        if (result && result.value) {
          const parsed = JSON.parse(result.value);
          setDefenses(parsed.length ? parsed.map(migrateDefense) : SEED_DEFENSES);
        } else {
          setDefenses(SEED_DEFENSES);
        }
      } catch (err) {
        setDefenses(SEED_DEFENSES);
      } finally {
        setDefensesLoaded(true);
      }
    })();
  }, []);

  useEffect(() => {
    if (!defensesLoaded) return;
    (async () => {
      try {
        const result = await window.storage.set("defense-library", JSON.stringify(defenses), false);
        if (!result) {
          setDefensesSaveError("La sauvegarde a échoué. Tes modifications ne sont pas persistées.");
        } else {
          setDefensesSaveError("");
        }
      } catch (err) {
        setDefensesSaveError("La sauvegarde a échoué. Tes modifications ne sont pas persistées.");
      }
    })();
  }, [defenses, defensesLoaded]);

  const handleDefenseFormChange = (field, value) =>
    setDefenseForm((f) => ({ ...f, [field]: value }));

  const addSimRow = () => {
    if (!simRowDefenseId) return;
    const qty = parseInt(simRowQty);
    if (isNaN(qty) || qty <= 0) return;
    const defense = combatDefenses.find((d) => d.id === parseInt(simRowDefenseId) || d.id === simRowDefenseId);
    if (!defense) return;
    setSimComposition((prev) => [...prev, { id: Date.now(), defense, qty }]);
    setSimRowDefenseId("");
    setSimRowQty("");
  };

  const removeSimRow = (id) => {
    setSimComposition((prev) => prev.filter((r) => r.id !== id));
  };

  const runSimulation = () => {
    const damage = parseFloat(enemyDamagePerRound) || 0;
    const shots = parseInt(enemyShotsPerRound) || 0;
    if (!simComposition.length || damage <= 0 || shots <= 0) {
      setSimResults(null);
      return;
    }
    setSimRunning(true);
    // Laisse le temps au bouton de refléter l'état "en cours" avant le calcul (synchrone).
    setTimeout(() => {
      const results = runDilutionSimulation(
        simComposition.map((r) => ({ defense: r.defense, qty: r.qty })),
        damage,
        shots,
        300
      );
      setSimResults(results);
      setSimRunning(false);
    }, 30);
  };

  const addDefense = () => {
    const { name, fer, cristal, ether, attaque, cadence, structure, bouclier, cBou, cCoq, couv } = defenseForm;
    const f = parseFloat(fer);
    const c = parseFloat(cristal);
    const e = parseFloat(ether);
    const a = parseFloat(attaque);
    const s = parseFloat(structure);
    const b = parseFloat(bouclier);
    const cBouVal = cBou.trim() === "" ? null : parseFloat(cBou);
    const cCoqVal = cCoq.trim() === "" ? null : parseFloat(cCoq);
    const couvVal = couv.trim() === "" ? null : parseFloat(couv);

    if (!name.trim()) {
      setDefenseError("Donne un nom à cette défense.");
      return;
    }
    if ([f, c, e, a, s, b].some((v) => isNaN(v) || v < 0)) {
      setDefenseError("Tous les champs doivent être des nombres positifs ou nuls.");
      return;
    }
    if ([cBouVal, cCoqVal, couvVal].some((v) => v !== null && (isNaN(v) || v < 0))) {
      setDefenseError("Les champs C-BOU, C-COQ et COUV doivent être des nombres positifs ou nuls (ou vides).");
      return;
    }

    setDefenseError("");
    const cost = weightedCost(f, c, e);
    setDefenses((prev) => [
      ...prev,
      {
        id: Date.now(),
        name: name.trim(),
        fer: f,
        cristal: c,
        ether: e,
        cost,
        attaque: a,
        cadence: parseFloat(cadence) > 0 ? parseFloat(cadence) : 1,
        structure: s,
        bouclier: b,
        cBou: cBouVal,
        cCoq: cCoqVal,
        couv: couvVal,
        ratioAttaque: cost > 0 ? a / cost : 0,
        ratioStructure: cost > 0 ? s / cost : 0,
        ratioBouclier: cost > 0 ? b / cost : 0,
        ratioSurvie: cost > 0 ? (s + b) / cost : 0,
        ratioGlobal: cost > 0 ? (a + s + b) / cost : 0,
      },
    ]);
    setDefenseForm(emptyDefenseForm);
  };

  const removeDefense = (id) => {
    setDefenses((prev) => prev.filter((d) => d.id !== id));
  };

  // Défenses avec les boosts de recherche DÉFENSIVES appliqués. Ils sont distincts
  // des boosts de flotte : mesuré en combat, une défense ne reçoit qu'environ +7%
  // là où la flotte reçoit +332% en attaque.
  const boostedDefenses = useMemo(() => {
    const fA = 1 + (parseFloat(boostDefAttaque) || 0) / 100;
    const fS = 1 + (parseFloat(boostDefStructure) || 0) / 100;
    const fB = 1 + (parseFloat(boostDefBouclier) || 0) / 100;
    return defenses.map((d) => {
      const attaque = d.attaque * fA;
      const structure = d.structure * fS;
      const bouclier = d.bouclier * fB;
      const cost = d.cost;
      return {
        ...d,
        attaque,
        structure,
        bouclier,
        ratioAttaque: cost > 0 ? attaque / cost : 0,
        ratioStructure: cost > 0 ? structure / cost : 0,
        ratioBouclier: cost > 0 ? bouclier / cost : 0,
        ratioSurvie: cost > 0 ? (structure + bouclier) / cost : 0,
        ratioGlobal: cost > 0 ? (attaque + structure + bouclier) / cost : 0,
      };
    });
  }, [defenses, boostDefAttaque, boostDefStructure, boostDefBouclier]);

  // Les défenses de couverture (Égide de Trame et assimilées) ont un rôle de
  // protection collective, pas de combat direct — on les exclut du comparatif de
  // ratios pour ne pas fausser le classement, et on les affiche à part.
  const combatDefenses = useMemo(
    () => boostedDefenses.filter((d) => d.couv === null || d.couv === undefined),
    [boostedDefenses]
  );
  const coverageDefenses = useMemo(
    () => boostedDefenses.filter((d) => d.couv !== null && d.couv !== undefined),
    [boostedDefenses]
  );

  // --- Planificateur de défense (mécanique des critiques) ---
  // Tuer un vaisseau ennemi exige DEUX critiques la même manche sur la même cible :
  // un C-BOU (neutralise le bouclier) puis un C-COQ (détruit la coque, bloqué si
  // le bouclier tient encore). D'où un produit, pas une somme.
  const [defCibles, setDefCibles] = useState("");
  const [defTours, setDefTours] = useState("8");
  const [defIdCbou, setDefIdCbou] = useState("");
  const [defIdCcoq, setDefIdCcoq] = useState("");
  const [defQteCbou, setDefQteCbou] = useState("");
  const [defQteCcoq, setDefQteCcoq] = useState("");

  const defenseursCbou = useMemo(
    () => combatDefenses.filter((d) => d.cBou !== null && d.cBou !== undefined),
    [combatDefenses]
  );
  const defenseursCcoq = useMemo(
    () => combatDefenses.filter((d) => d.cCoq !== null && d.cCoq !== undefined),
    [combatDefenses]
  );

  const bestDefenseAttaqueId = useMemo(() => {
    if (!combatDefenses.length) return null;
    return combatDefenses.reduce((best, d) => (d.ratioAttaque > best.ratioAttaque ? d : best), combatDefenses[0]).id;
  }, [combatDefenses]);
  const bestDefenseStructureId = useMemo(() => {
    if (!combatDefenses.length) return null;
    return combatDefenses.reduce((best, d) => (d.ratioStructure > best.ratioStructure ? d : best), combatDefenses[0]).id;
  }, [combatDefenses]);
  const bestDefenseBouclierId = useMemo(() => {
    if (!combatDefenses.length) return null;
    return combatDefenses.reduce((best, d) => (d.ratioBouclier > best.ratioBouclier ? d : best), combatDefenses[0]).id;
  }, [combatDefenses]);
  const bestDefenseSurvieId = useMemo(() => {
    if (!combatDefenses.length) return null;
    return combatDefenses.reduce((best, d) => (d.ratioSurvie > best.ratioSurvie ? d : best), combatDefenses[0]).id;
  }, [combatDefenses]);
  const bestDefenseGlobalId = useMemo(() => {
    if (!combatDefenses.length) return null;
    return combatDefenses.reduce((best, d) => (d.ratioGlobal > best.ratioGlobal ? d : best), combatDefenses[0]).id;
  }, [combatDefenses]);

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

  const byCategory = (cat) => boostedLibrary.filter((c) => c.category === cat);

  const handleFormChange = (field, value) => setForm((f) => ({ ...f, [field]: value }));

  const addComponent = () => {
    const {
      category,
      name,
      fer,
      cristal,
      ether,
      volume,
      vitesse,
      blindage,
      attaque,
      pointsBouclier,
      pilotesRequis,
      informaticiensRequis,
      techniciensRequis,
      personnelType,
    } = form;
    const f = parseFloat(fer);
    const c = parseFloat(cristal);
    const e = parseFloat(ether);

    if (category !== "personnel" && !name.trim()) {
      setError("Donne un nom à ce composant.");
      return;
    }
    if ([f, c, e].some((v) => isNaN(v) || v < 0)) {
      setError("Les coûts en fer, cristal et éther doivent être des nombres positifs.");
      return;
    }
    let vol = null;
    let vit = null;
    let blindageVal = null;
    let attaqueVal = null;
    let pointsBouclierVal = null;
    let personnelRequis = null;
    let finalName = name.trim();

    if (category === "infrastructure") {
      vol = parseFloat(volume);
      const p1 = parseFloat(pilotesRequis);
      const p2 = parseFloat(informaticiensRequis);
      const p3 = parseFloat(techniciensRequis);
      if (isNaN(vol) || vol <= 0) {
        setError("Le volume total de l'infrastructure doit être un nombre positif.");
        return;
      }
      if ([p1, p2, p3].some((v) => isNaN(v) || v < 0)) {
        setError("Le nombre de pilotes, informaticiens et techniciens requis doit être positif ou nul.");
        return;
      }
      personnelRequis = { pilote: p1, informaticien: p2, technicien: p3 };
    } else if (category === "reacteur") {
      vol = parseFloat(volume);
      vit = parseFloat(vitesse);
      if (isNaN(vol) || vol <= 0) {
        setError("Le volume unitaire doit être un nombre positif.");
        return;
      }
      if (isNaN(vit) || vit <= 0) {
        setError("La vitesse unitaire du réacteur doit être un nombre positif.");
        return;
      }
    } else if (category === "coque") {
      vol = parseFloat(volume);
      blindageVal = parseFloat(blindage);
      if (isNaN(vol) || vol <= 0) {
        setError("Le volume unitaire doit être un nombre positif.");
        return;
      }
      if (isNaN(blindageVal) || blindageVal < 0) {
        setError("Le point de blindage doit être un nombre positif ou nul.");
        return;
      }
    } else if (category === "arme") {
      vol = parseFloat(volume);
      attaqueVal = parseFloat(attaque);
      if (isNaN(vol) || vol <= 0) {
        setError("Le volume unitaire doit être un nombre positif.");
        return;
      }
      if (isNaN(attaqueVal) || attaqueVal < 0) {
        setError("La valeur d'attaque doit être un nombre positif ou nul.");
        return;
      }
    } else if (category === "bouclier") {
      vol = parseFloat(volume);
      pointsBouclierVal = parseFloat(pointsBouclier);
      if (isNaN(vol) || vol <= 0) {
        setError("Le volume unitaire doit être un nombre positif.");
        return;
      }
      if (isNaN(pointsBouclierVal) || pointsBouclierVal < 0) {
        setError("Les points de bouclier doivent être un nombre positif ou nul.");
        return;
      }
    } else if (category === "personnel") {
      finalName = personnelType;
    }

    setError("");
    setLibrary((prev) => [
      ...prev,
      {
        id: Date.now(),
        category,
        name: finalName,
        personnelType: category === "personnel" ? personnelType : null,
        fer: f,
        cristal: c,
        ether: e,
        cost: weightedCost(f, c, e),
        volume: vol,
        vitesse: vit,
        blindage: blindageVal,
        attaque: attaqueVal,
        pointsBouclier: pointsBouclierVal,
        personnelRequis,
      },
    ]);
    setForm({ ...emptyForm, category });
  };

  const removeComponent = (id) => {
    setLibrary((prev) => prev.filter((c) => c.id !== id));
    setBuild((b) => {
      const nb = { ...b };
      ["infraId", "coqueId", "reacteurId", "armeId", "bouclierId", "piloteId", "informaticienId", "technicienId"].forEach((k) => {
        if (nb[k] === id) nb[k] = "";
      });
      return nb;
    });
  };

  const findById = (id) => boostedLibrary.find((c) => String(c.id) === String(id));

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

  const bestCombos = useMemo(() => {
    const infras = byCategory("infrastructure");
    const coques = byCategory("coque");
    const reacteurs = byCategory("reacteur");
    const armes = byCategory("arme");
    const pilote = cheapestOfType("Pilote");
    const informaticien = cheapestOfType("Informaticien");
    const technicien = cheapestOfType("Technicien");

    if (
      !infras.length ||
      !coques.length ||
      !reacteurs.length ||
      !armes.length ||
      !pilote ||
      !informaticien ||
      !technicien
    ) {
      return [];
    }

    const results = [];
    for (const infra of infras) {
      for (const coque of coques) {
        for (const reacteur of reacteurs) {
          for (const arme of armes) {
            const b = {
              infraId: infra.id,
              coqueId: coque.id,
              coqueQty: 1,
              reacteurId: reacteur.id,
              reacteurQty: 1,
              armeId: arme.id,
              armeQty: 1,
              bouclierId: "",
              bouclierQty: 0,
              piloteId: pilote.id,
              informaticienId: informaticien.id,
              technicienId: technicien.id,
            };
            const totals = computeTotals(b);
            if (totals && totals.valid) {
              results.push({ build: b, totals });
            }
          }
        }
      }
    }
    return results.sort((a, b) => b.totals.ratio - a.totals.ratio).slice(0, 15);
  }, [library]);

  const top10Simple = useMemo(() => bestCombos.slice(0, 10), [bestCombos]);

  const [nombreTypes, setNombreTypes] = useState(2);


  const [savedAttackShips, setSavedAttackShips] = useState([]);
  const [editingShipId, setEditingShipId] = useState(null);
  const [editBuild, setEditBuild] = useState(null);

  const startEditingShip = (s) => {
    setEditingShipId(s.id);
    setEditBuild({
      infraId: s.infraId || "",
      coqueId: s.coqueId || "",
      coqueQty: s.coqueQty || 1,
      reacteurId: s.reacteurId || "",
      reacteurQty: s.reacteurQty || 1,
      armeId: s.armeId || "",
      armeQty: s.armeQty || 1,
      bouclierId: s.bouclierId || "",
      bouclierQty: s.bouclierQty || 0,
    });
  };

  const cancelEditingShip = () => {
    setEditingShipId(null);
    setEditBuild(null);
  };

  // --- Catégories de la Bibliothèque de vaisseaux ---
  const [shipCategories, setShipCategories] = useState([]);
  const [categoriesLoaded, setCategoriesLoaded] = useState(false);
  const [newCategoryName, setNewCategoryName] = useState("");
  const [newCategoryDesc, setNewCategoryDesc] = useState("");
  const [vaisseauxView, setVaisseauxView] = useState("sans-affectation");
  const [comparateurView, setComparateurView] = useState("sans-affectation");

  useEffect(() => {
    try {
      const raw = localStorage.getItem("ship-categories");
      if (raw) setShipCategories(JSON.parse(raw));
    } catch (err) {
      // rien de sauvegardé encore
    } finally {
      setCategoriesLoaded(true);
    }
  }, []);

  useEffect(() => {
    if (!categoriesLoaded) return;
    try {
      localStorage.setItem("ship-categories", JSON.stringify(shipCategories));
    } catch (err) {
      // stockage indisponible — on ignore silencieusement
    }
  }, [shipCategories, categoriesLoaded]);

  const createShipCategory = () => {
    const name = newCategoryName.trim();
    if (!name) return;
    setShipCategories((prev) => [
      ...prev,
      { id: Date.now(), name, description: newCategoryDesc.trim() },
    ]);
    setNewCategoryName("");
    setNewCategoryDesc("");
  };

  const deleteShipCategory = (id) => {
    const hasShips = savedAttackShips.some((s) => String(s.categoryId) === String(id));
    if (hasShips) return;
    setShipCategories((prev) => prev.filter((c) => c.id !== id));
    if (String(vaisseauxView) === String(id)) setVaisseauxView("sans-affectation");
    if (String(comparateurView) === String(id)) setComparateurView("sans-affectation");
  };

  const assignShipCategory = (shipId, categoryId) => {
    // Les valeurs de <select> sont toujours des chaînes ; les id de catégorie sont
    // des nombres (Date.now()) — on reconvertit pour que les comparaisons ===
    // fonctionnent (filtre "sans affectation", regroupement par catégorie).
    const normalized = categoryId === "" ? "" : Number(categoryId);
    setSavedAttackShips((prev) =>
      prev.map((s) => (s.id === shipId ? { ...s, categoryId: normalized } : s))
    );
  };

  // --- Comparateur de modèles : sélection de vaisseaux de la Bibliothèque de
  // vaisseaux (Concepteur de vaisseau), calcul des 6 ratios à partir de leurs
  // stats déjà enregistrées. Plus de création de modèle ici.
  const [selectedShipIds, setSelectedShipIds] = useState([]);
  const [afficherComparatif, setAfficherComparatif] = useState(false);

  const toggleSelectedShip = (id) => {
    setSelectedShipIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  // Calcule les 6 ratios d'un vaisseau enregistré à partir de ses stats déjà connues.
  const calculerModeleDepuisVaisseau = (s) => {
    const valeurRessources = s.valeurRessources || 0;
    const cadence = s.cadenceTir || 0;
    const attaque = s.attaque || 0;
    const coque = s.blindage || 0;
    const bouclier = s.pointsBouclier || 0;
    const vitesse = s.vitesse || 0;
    const survie = coque + bouclier;
    const fer = s.fer || 0;
    const cristal = s.cristal || 0;
    const ether = s.ether || 0;

    return {
      id: s.id,
      nom: s.name || `${s.infraName} / ${s.armeName}`,
      infraNom: s.infraName,
      composants: [s.coqueName, s.armeName, s.bouclierName].filter((c) => c && c !== "—"),
      valeurRessources, attaque, cadence, coque, bouclier, vitesse, fer, cristal, ether,
      degatsParTir: cadence > 0 ? attaque / cadence : 0,
      degatsParRessource: valeurRessources > 0 ? attaque / valeurRessources : 0,
      coutParTir: cadence > 0 ? valeurRessources / cadence : null,
      pvParRessource: valeurRessources > 0 ? survie / valeurRessources : 0,
      ratioBouclierCoque: coque > 0 ? bouclier / coque : null,
      coutParCible: valeurRessources,
      // Puissance de combat : attaque × survie, pas attaque + survie — un vaisseau
      // sans attaque ou sans survie ne vaut rien en combat réel, la multiplication
      // le reflète (l'addition masquerait ce défaut).
      ratioCombat: valeurRessources > 0 ? (attaque * survie) / valeurRessources : 0,
      // Équilibre : penche vers la survie (>1) ou vers l'attaque (<1). Indicatif,
      // pas un score à maximiser.
      ratioEquilibre: attaque > 0 ? survie / attaque : null,
    };
  };

  const modelesCalcules = useMemo(
    () =>
      savedAttackShips
        .filter((s) => selectedShipIds.includes(s.id))
        .map(calculerModeleDepuisVaisseau),
    [savedAttackShips, selectedShipIds]
  );
  const [enemyComposition, setEnemyComposition] = useState([]);
  const [enemyRowName, setEnemyRowName] = useState("");
  const [enemyRowAttaque, setEnemyRowAttaque] = useState("");
  const [enemyRowCadenceTir, setEnemyRowCadenceTir] = useState("");
  const [enemyRowBlindage, setEnemyRowBlindage] = useState("");
  const [enemyRowBouclier, setEnemyRowBouclier] = useState("");
  const [enemyRowQty, setEnemyRowQty] = useState("");
  const [battleResults, setBattleResults] = useState(null);
  const [battleRunning, setBattleRunning] = useState(false);

  const addEnemyRow = () => {
    const attaque = parseFloat(enemyRowAttaque);
    const blindage = parseFloat(enemyRowBlindage);
    const bouclier = parseFloat(enemyRowBouclier) || 0;
    const qty = parseInt(enemyRowQty);
    const cadenceTir = parseFloat(enemyRowCadenceTir) || 1;
    if (!enemyRowName.trim() || isNaN(attaque) || isNaN(blindage) || isNaN(qty) || qty <= 0) return;
    setEnemyComposition((prev) => [
      ...prev,
      { id: Date.now(), name: enemyRowName.trim(), attaque, cadenceTir, blindage, bouclier, qty },
    ]);
    setEnemyRowName("");
    setEnemyRowAttaque("");
    setEnemyRowCadenceTir("");
    setEnemyRowBlindage("");
    setEnemyRowBouclier("");
    setEnemyRowQty("");
  };

  const removeEnemyRow = (id) => {
    setEnemyComposition((prev) => prev.filter((r) => r.id !== id));
  };

  const runBattleSim = () => {
    const ourFleet = savedAttackShips
      .filter((s) => s.simQty > 0)
      .map((s) => ({
        name: s.name || `${s.infraName} / ${s.armeName}`,
        attaque: s.attaque,
        cadenceTir: s.cadenceTir,
        blindage: s.blindage,
        bouclier: s.pointsBouclier,
        qty: s.simQty,
      }));
    if (!ourFleet.length || !enemyComposition.length) {
      setBattleResults(null);
      return;
    }
    setBattleRunning(true);
    setTimeout(() => {
      const result = runFleetBattleSimulation(
        ourFleet,
        enemyComposition.map((e) => ({
          name: e.name,
          attaque: e.attaque,
          cadenceTir: e.cadenceTir,
          blindage: e.blindage,
          bouclier: e.bouclier,
          qty: e.qty,
        })),
        250
      );
      setBattleResults(result);
      setBattleRunning(false);
    }, 30);
  };
  const [savedAttackShipsLoaded, setSavedAttackShipsLoaded] = useState(false);

  useEffect(() => {
    try {
      const raw = localStorage.getItem("attaque-saved-ships");
      if (raw) {
        const parsed = JSON.parse(raw);
        setSavedAttackShips(parsed.map((s) => ({ name: "", simQty: 0, vitesse: 0, categoryId: "", ...s })));
      }
    } catch (err) {
      // rien de sauvegardé encore
    } finally {
      setSavedAttackShipsLoaded(true);
    }
  }, []);

  useEffect(() => {
    if (!savedAttackShipsLoaded) return;
    try {
      localStorage.setItem("attaque-saved-ships", JSON.stringify(savedAttackShips));
    } catch (err) {
      // stockage indisponible (mode privé, quota...) — on ignore silencieusement
    }
  }, [savedAttackShips, savedAttackShipsLoaded]);

  const removeSavedAttackShip = (id) => {
    setSavedAttackShips((prev) => prev.filter((s) => s.id !== id));
  };

  const updateSavedAttackShipName = (id, name) => {
    setSavedAttackShips((prev) => prev.map((s) => (s.id === id ? { ...s, name } : s)));
  };

  const updateSavedAttackShipSimQty = (id, simQty) => {
    setSavedAttackShips((prev) => prev.map((s) => (s.id === id ? { ...s, simQty } : s)));
  };
  // --- Onglet "Contrer une flotte" : logique inversée ---
  // On part de la flotte ennemie, et on cherche le design le moins cher (avec la
  // quantité minimale) qui atteint le taux de victoire visé, en évaluant chaque
  // candidat par simulation Monte-Carlo plutôt que par des seuils arbitraires.
  const [cfEnemyComposition, setCfEnemyComposition] = useState([]);
  const [cfEnemyName, setCfEnemyName] = useState("");
  const [cfEnemyAttaque, setCfEnemyAttaque] = useState("");
  const [cfEnemyCadence, setCfEnemyCadence] = useState("");
  const [cfEnemyBlindage, setCfEnemyBlindage] = useState("");
  const [cfEnemyBouclier, setCfEnemyBouclier] = useState("");
  const [cfEnemyQty, setCfEnemyQty] = useState("");
  const [cfTargetWinRate, setCfTargetWinRate] = useState("90");
  const [cfResults, setCfResults] = useState(null);
  const [cfRunning, setCfRunning] = useState(false);
  const [cfProgress, setCfProgress] = useState("");

  const addCfEnemyRow = () => {
    const attaque = parseFloat(cfEnemyAttaque);
    const blindage = parseFloat(cfEnemyBlindage);
    const bouclier = parseFloat(cfEnemyBouclier) || 0;
    const cadenceTir = parseFloat(cfEnemyCadence) || 1;
    const qty = parseInt(cfEnemyQty);
    if (!cfEnemyName.trim() || isNaN(attaque) || isNaN(blindage) || isNaN(qty) || qty <= 0) return;
    setCfEnemyComposition((prev) => [
      ...prev,
      { id: Date.now(), name: cfEnemyName.trim(), attaque, cadenceTir, blindage, bouclier, qty },
    ]);
    setCfEnemyName("");
    setCfEnemyAttaque("");
    setCfEnemyCadence("");
    setCfEnemyBlindage("");
    setCfEnemyBouclier("");
    setCfEnemyQty("");
  };

  const removeCfEnemyRow = (id) => {
    setCfEnemyComposition((prev) => prev.filter((r) => r.id !== id));
  };

  const runCounterFleetSearch = () => {
    const infras = byCategory("infrastructure");
    const coques = byCategory("coque");
    const armes = byCategory("arme");
    const boucliers = byCategory("bouclier");
    const reacteur = cheapestReacteurByValeur();
    const pilote = cheapestOfType("Pilote");
    const informaticien = cheapestOfType("Informaticien");
    const technicien = cheapestOfType("Technicien");

    if (
      !infras.length || !coques.length || !armes.length || !boucliers.length ||
      !reacteur || !pilote || !informaticien || !technicien || !cfEnemyComposition.length
    ) {
      setCfResults([]);
      return;
    }

    const targetWin = (parseFloat(cfTargetWinRate) || 90) / 100;
    const enemyFleet = cfEnemyComposition.map((e) => ({
      name: e.name, attaque: e.attaque, cadenceTir: e.cadenceTir,
      blindage: e.blindage, bouclier: e.bouclier, qty: e.qty,
    }));
    const enemyTotalHp = enemyFleet.reduce((s, e) => s + (e.blindage + e.bouclier) * e.qty, 0);
    const reacteurQty = 2;

    setCfRunning(true);
    setCfProgress("Génération des designs candidats…");

    setTimeout(() => {
      // 1. Génère un jeu de designs candidats variés : pour chaque combinaison
      // infra/coque/arme/bouclier, on remplit le volume disponible selon
      // plusieurs répartitions arme/défense, pour couvrir le spectre
      // "glass cannon" ↔ "tank".
      const designs = [];
      for (const infra of infras) {
        for (const coque of coques) {
          for (const arme of armes) {
            for (const bouclier of boucliers) {
              const volumeReacteur = reacteur.volume * reacteurQty;
              const volumeDispo = infra.volume - volumeReacteur;
              if (volumeDispo <= 0) continue;

              for (const partArme of [0.3, 0.5, 0.7, 0.85]) {
                for (const partCoque of [0.4, 0.6, 0.8]) {
                  const volArme = volumeDispo * partArme;
                  const volDefense = volumeDispo * (1 - partArme);
                  const armeQty = Math.floor(volArme / arme.volume);
                  const coqueQty = Math.floor((volDefense * partCoque) / coque.volume);
                  const bouclierQty = Math.floor((volDefense * (1 - partCoque)) / bouclier.volume);
                  if (armeQty < 1 || coqueQty < 1 || bouclierQty < 1) continue;

                  const volumeUsed =
                    coque.volume * coqueQty + volumeReacteur +
                    arme.volume * armeQty + bouclier.volume * bouclierQty;
                  const fret = infra.volume - volumeUsed;
                  if (fret < 0) continue;

                  const pr = infra.personnelRequis;
                  const fer = infra.fer + coque.fer*coqueQty + reacteur.fer*reacteurQty +
                    arme.fer*armeQty + bouclier.fer*bouclierQty +
                    pr.pilote*pilote.fer + pr.informaticien*informaticien.fer + pr.technicien*technicien.fer;
                  const cristal = infra.cristal + coque.cristal*coqueQty + reacteur.cristal*reacteurQty +
                    arme.cristal*armeQty + bouclier.cristal*bouclierQty +
                    pr.pilote*pilote.cristal + pr.informaticien*informaticien.cristal + pr.technicien*technicien.cristal;
                  const ether = infra.ether + coque.ether*coqueQty + reacteur.ether*reacteurQty +
                    arme.ether*armeQty + bouclier.ether*bouclierQty +
                    pr.pilote*pilote.ether + pr.informaticien*informaticien.ether + pr.technicien*technicien.ether;

                  designs.push({
                    infra, coque, arme, bouclier, reacteur,
                    coqueQty, armeQty, bouclierQty, reacteurQty, fret,
                    attaque: arme.attaque * armeQty,
                    cadenceTir: armeQty,
                    blindage: coque.blindage * coqueQty,
                    bouclier_pts: bouclier.pointsBouclier * bouclierQty,
                    valeurRessources: fer*1 + cristal*1.5 + ether*3,
                    fer, cristal, ether,
                    build: {
                      infraId: infra.id, coqueId: coque.id, coqueQty,
                      reacteurId: reacteur.id, reacteurQty,
                      armeId: arme.id, armeQty,
                      bouclierId: bouclier.id, bouclierQty,
                      piloteId: pilote.id, informaticienId: informaticien.id, technicienId: technicien.id,
                    },
                  });
                }
              }
            }
          }
        }
      }

      if (!designs.length) {
        setCfResults([]);
        setCfRunning(false);
        setCfProgress("");
        return;
      }

      // 2. Pré-filtre rapide : on ne garde que les designs les plus prometteurs
      // (meilleur rapport puissance+résistance / coût), pour que la simulation
      // reste rapide.
      const scored = designs.map((d) => ({
        ...d,
        heuristic: (d.attaque + d.blindage + d.bouclier_pts) / d.valeurRessources,
      }));
      scored.sort((a, b) => b.heuristic - a.heuristic);
      const shortlist = scored.slice(0, 18);

      // 3. Pour chaque design retenu, dichotomie sur la quantité : on cherche le
      // plus petit nombre de vaisseaux atteignant le taux de victoire visé.
      const evaluated = [];
      for (const d of shortlist) {
        const perShipHp = d.blindage + d.bouclier_pts;
        const roughQty = Math.max(2, Math.ceil((enemyTotalHp / Math.max(1, perShipHp)) * 0.5));
        let lo = 1;
        let hi = Math.min(3000, roughQty * 6);

        const check = (qty, trials) =>
          evaluateFleetVsEnemy(
            [{ name: "candidat", attaque: d.attaque, cadenceTir: d.cadenceTir, blindage: d.blindage, bouclier: d.bouclier_pts, qty }],
            enemyFleet,
            trials
          );

        const hiCheck = check(hi, 20);
        if (hiCheck.winRate < targetWin) continue; // ce design ne peut pas gagner

        while (lo < hi) {
          const mid = Math.floor((lo + hi) / 2);
          const r = check(mid, 20);
          if (r.winRate >= targetWin) hi = mid;
          else lo = mid + 1;
        }

        // Vérification finale plus précise sur la quantité retenue.
        const finalCheck = check(lo, 80);
        if (finalCheck.winRate < targetWin) continue;

        evaluated.push({
          ...d,
          qty: lo,
          winRate: finalCheck.winRate,
          survivalRate: finalCheck.ourSurvivalRate,
          totalValeurRessources: d.valeurRessources * lo,
          totalFer: d.fer * lo,
          totalCristal: d.cristal * lo,
          totalEther: d.ether * lo,
          totalFret: d.fret * lo,
        });
      }

      evaluated.sort((a, b) => a.totalValeurRessources - b.totalValeurRessources);
      setCfResults(evaluated.slice(0, 10));
      setCfRunning(false);
      setCfProgress("");
    }, 30);
  };

  const [generatedMultiFleet, setGeneratedMultiFleet] = useState(null);
  const [simpleFleet, setSimpleFleet] = useState(null);
  const [hasGeneratedSimpleFleet, setHasGeneratedSimpleFleet] = useState(false);
  const [hasGeneratedMultiFleet, setHasGeneratedMultiFleet] = useState(false);

  const cheapestReacteurByValeur = () => {
    const reacteurs = byCategory("reacteur");
    if (!reacteurs.length) return null;
    return reacteurs.reduce((best, r) => {
      const val = r.fer * 1 + r.cristal * 1.5 + r.ether * 3;
      const bestVal = best.fer * 1 + best.cristal * 1.5 + best.ether * 3;
      return val < bestVal ? r : best;
    }, reacteurs[0]);
  };

  // Fonction cœur réutilisable : calcule la flotte optimale (K types max) pour des
  // seuils donnés. Utilisée à la fois par le concepteur complet et par le générateur
  // simple (gain seul, sans critères de combat).
  const computeOptimalFleet = ({
    seuilBouclier,
    seuilBlindage,
    seuilAttaquePerShip,
    seuilAttaque,
    gainVise,
    K,
  }) => {
    const infras = byCategory("infrastructure");
    const coques = byCategory("coque");
    const armes = byCategory("arme");
    const boucliers = byCategory("bouclier");
    const reacteur = cheapestReacteurByValeur();
    const pilote = cheapestOfType("Pilote");
    const informaticien = cheapestOfType("Informaticien");
    const technicien = cheapestOfType("Technicien");

    if (
      !infras.length ||
      !coques.length ||
      !armes.length ||
      !boucliers.length ||
      !reacteur ||
      !pilote ||
      !informaticien ||
      !technicien
    ) {
      return null;
    }

    const reacteurQty = 2;

    const candidates = [];
    for (const infra of infras) {
      for (const coque of coques) {
        for (const arme of armes) {
          for (const bouclier of boucliers) {
            const coqueQty =
              coque.blindage > 0 ? Math.max(1, Math.ceil(seuilBlindage / coque.blindage)) : 1;
            const bouclierQty =
              bouclier.pointsBouclier > 0
                ? Math.max(1, Math.ceil(seuilBouclier / bouclier.pointsBouclier))
                : 1;
            const armeQty =
              arme.attaque > 0 ? Math.max(1, Math.ceil(seuilAttaquePerShip / arme.attaque)) : 1;

            const volumeUsed =
              coque.volume * coqueQty +
              reacteur.volume * reacteurQty +
              arme.volume * armeQty +
              bouclier.volume * bouclierQty;
            const fret = infra.volume - volumeUsed;
            if (fret < 0) continue;
            if (coque.blindage * coqueQty < seuilBlindage) continue;
            if (bouclier.pointsBouclier * bouclierQty < seuilBouclier) continue;
            if (arme.attaque * armeQty < seuilAttaquePerShip) continue;

            const pr = infra.personnelRequis;
            const fer =
              infra.fer +
              coque.fer * coqueQty +
              reacteur.fer * reacteurQty +
              arme.fer * armeQty +
              bouclier.fer * bouclierQty +
              pr.pilote * pilote.fer +
              pr.informaticien * informaticien.fer +
              pr.technicien * technicien.fer;
            const cristal =
              infra.cristal +
              coque.cristal * coqueQty +
              reacteur.cristal * reacteurQty +
              arme.cristal * armeQty +
              bouclier.cristal * bouclierQty +
              pr.pilote * pilote.cristal +
              pr.informaticien * informaticien.cristal +
              pr.technicien * technicien.cristal;
            const ether =
              infra.ether +
              coque.ether * coqueQty +
              reacteur.ether * reacteurQty +
              arme.ether * armeQty +
              bouclier.ether * bouclierQty +
              pr.pilote * pilote.ether +
              pr.informaticien * informaticien.ether +
              pr.technicien * technicien.ether;

            candidates.push({
              infra,
              coque,
              reacteur,
              arme,
              bouclier,
              coqueQty,
              reacteurQty,
              armeQty,
              bouclierQty,
              fret,
              attaque: arme.attaque * armeQty,
              blindage: coque.blindage * coqueQty,
              pointsBouclier: bouclier.pointsBouclier * bouclierQty,
              valeurRessources: fer * 1 + cristal * 1.5 + ether * 3,
              fer,
              cristal,
              ether,
              build: {
                infraId: infra.id,
                coqueId: coque.id,
                coqueQty,
                reacteurId: reacteur.id,
                reacteurQty,
                armeId: arme.id,
                armeQty,
                bouclierId: bouclier.id,
                bouclierQty,
                piloteId: pilote.id,
                informaticienId: informaticien.id,
                technicienId: technicien.id,
              },
            });
          }
        }
      }
    }

    if (!candidates.length) {
      return null;
    }

    // 2. Filtre de Pareto (fret, attaque, coût) pour ne garder que les candidats
    // réellement utiles, puis on plafonne à 18 pour que la recherche combinatoire
    // reste rapide.
    let pareto = paretoFilterCandidates(candidates);
    if (pareto.length > 18) {
      pareto = [...pareto].sort((a, b) => a.valeurRessources - b.valeurRessources).slice(0, 18);
    }

    const targets = { fret: gainVise, attaque: seuilAttaque, valeurRessources: gainVise };

    // 3. Teste toutes les combinaisons de K types parmi les candidats retenus, et
    // garde la moins chère qui atteint les 3 cibles de flotte simultanément.
    const typeCombos = combinationsOfIndices(pareto.length, Math.min(K, pareto.length));
    let best = null;
    for (const combo of typeCombos) {
      const types = combo.map((i) => pareto[i]);
      const vertex = bestVertexForTypeSet(types, targets);
      if (vertex && (!best || vertex.cost < best.cost)) {
        best = { types, qtys: vertex.qtys, cost: vertex.cost };
      }
    }

    if (!best) {
      return null;
    }

    // 4. Arrondit chaque quantité à l'entier supérieur (garantit qu'on ne descend
    // jamais sous les cibles) et recalcule les totaux finaux.
    const finalTypes = best.types
      .map((t, i) => ({ ...t, qty: Math.ceil(best.qtys[i] - 1e-6) }))
      .filter((t) => t.qty > 0);

    const totals = finalTypes.reduce(
      (acc, t) => ({
        fret: acc.fret + t.fret * t.qty,
        attaque: acc.attaque + t.attaque * t.qty,
        valeurRessources: acc.valeurRessources + t.valeurRessources * t.qty,
        fer: acc.fer + t.fer * t.qty,
        cristal: acc.cristal + t.cristal * t.qty,
        ether: acc.ether + t.ether * t.qty,
        nbVaisseaux: acc.nbVaisseaux + t.qty,
      }),
      { fret: 0, attaque: 0, valeurRessources: 0, fer: 0, cristal: 0, ether: 0, nbVaisseaux: 0 }
    );

    return { types: finalTypes, totals };
  };

  const generateMultiFleet = () => {
    const result = computeOptimalFleet({
      seuilBouclier: parseFloat(minBouclierSeuil) || 0,
      seuilBlindage: parseFloat(minBlindage) || 0,
      seuilAttaquePerShip: parseFloat(minAttaquePerShip) || 0,
      seuilAttaque: parseFloat(minAttaque) || 0,
      gainVise: parseFloat(expeditionCap) || 0,
      K: nombreTypes,
    });
    setGeneratedMultiFleet(result);
    setHasGeneratedMultiFleet(true);
  };

  const generateSimpleFleet = () => {
    const result = computeOptimalFleet({
      seuilBouclier: 0,
      seuilBlindage: 0,
      seuilAttaquePerShip: 0,
      seuilAttaque: 0,
      gainVise: parseFloat(expeditionCap) || 0,
      K: 1,
    });
    setSimpleFleet(result);
    setHasGeneratedSimpleFleet(true);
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

  // Valeur ressources cliquable : affiche au clic le détail fer/cristal/éther
  // pour cette ligne précise. Un seul popover ouvert à la fois (par id de ligne).
  const [openCostBreakdown, setOpenCostBreakdown] = useState(null);
  const [costBreakdownCoords, setCostBreakdownCoords] = useState(null);
  const CostBreakdown = ({ rowId, fer, cristal, ether, total, align = "right" }) => {
    const isOpen = openCostBreakdown === rowId;
    const btnRef = useRef(null);

    const toggle = () => {
      if (!isOpen && btnRef.current) {
        const r = btnRef.current.getBoundingClientRect();
        setCostBreakdownCoords({ top: r.bottom + 6, left: r.left, right: window.innerWidth - r.right });
      }
      setOpenCostBreakdown(isOpen ? null : rowId);
    };

    return (
      <span className="relative inline-block">
        <button
          ref={btnRef}
          type="button"
          onClick={toggle}
          style={{
            cursor: "pointer",
            textDecoration: "underline",
            textDecorationStyle: "dotted",
            textDecorationColor: "#5A6673",
            textUnderlineOffset: "3px",
            background: "none",
            border: "none",
            padding: 0,
            font: "inherit",
            color: "inherit",
          }}
        >
          {fmtNum(total)}
        </button>
        {isOpen && costBreakdownCoords && (
          <div
            className="fixed z-50 p-3 rounded-lg text-left normal-case"
            style={{
              top: costBreakdownCoords.top,
              ...(align === "right" ? { right: costBreakdownCoords.right } : { left: costBreakdownCoords.left }),
              width: 200,
              background: "var(--bg-base)",
              border: "1px solid var(--accent)",
              boxShadow: "0 10px 30px rgba(0,0,0,0.5)",
              fontWeight: 400,
              letterSpacing: "normal",
            }}
          >
            <p className="text-[11px] mb-2" style={{ color: "var(--accent)", fontWeight: 600 }}>
              Coût par ressource
            </p>
            <div className="flex justify-between text-xs mb-1" style={{ fontFamily: "'JetBrains Mono', monospace" }}>
              <span style={{ color: "var(--text-secondary)" }}>Fer</span>
              <span style={{ color: "var(--text-primary)" }}>{fmtNum(fer)}</span>
            </div>
            <div className="flex justify-between text-xs mb-1" style={{ fontFamily: "'JetBrains Mono', monospace" }}>
              <span style={{ color: "var(--text-secondary)" }}>Cristal</span>
              <span style={{ color: "var(--text-primary)" }}>{fmtNum(cristal)}</span>
            </div>
            <div className="flex justify-between text-xs" style={{ fontFamily: "'JetBrains Mono', monospace" }}>
              <span style={{ color: "var(--text-secondary)" }}>Éther</span>
              <span style={{ color: "var(--text-primary)" }}>{fmtNum(ether)}</span>
            </div>
          </div>
        )}
      </span>
    );
  };

  // Rend le tableau des vaisseaux enregistrés pour une liste donnée (utilisé pour
  // "Sans affectation" et pour chaque catégorie de la Bibliothèque de vaisseaux).
  const renderShipsTable = (ships) => (
    <div className="rounded-xl overflow-hidden border border-white/5" style={{ border: "1px solid var(--border-strong)" }}>
      <div className="overflow-x-auto">
        <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
          <thead>
            <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
              <th className="text-left px-3 py-2 font-medium min-w-[200px]">Nom</th>
              <th className="text-left px-3 py-2 font-medium">Infra</th>
              <th className="text-left px-3 py-2 font-medium">Coque</th>
              <th className="text-left px-3 py-2 font-medium">Arme</th>
              <th className="text-left px-3 py-2 font-medium">Bouclier</th>
              <th className="text-right px-3 py-2 font-medium">Attaque</th>
              <th className="text-right px-3 py-2 font-medium">Cadence</th>
              <th className="text-right px-3 py-2 font-medium">Blindage</th>
              <th className="text-right px-3 py-2 font-medium">Bouclier (pts)</th>
              <th className="text-right px-3 py-2 font-medium">Fret</th>
              <th className="text-right px-3 py-2 font-medium">Valeur ressources</th>
              <th className="text-right px-3 py-2 font-medium">Qté simulation</th>
              <th className="text-left px-3 py-2 font-medium min-w-[160px]">Catégorie</th>
              <th className="px-3 py-2"></th>
            </tr>
          </thead>
          <tbody>
            {ships.map((s, i) => (
              <tr
                key={s.id}
                style={{
                  background: i % 2 === 0 ? "var(--bg-surface)" : "var(--bg-elevated)",
                  borderTop: "1px solid var(--border)",
                }}
              >
                <td className="px-3 py-2 min-w-[200px]">
                  <input
                    type="text"
                    placeholder={`${s.infraName} / ${s.armeName}`}
                    value={s.name}
                    onChange={(e) => {
                      const value = e.target.value;
                      setSavedAttackShips((prev) =>
                        prev.map((x) => (x.id === s.id ? { ...x, name: value } : x))
                      );
                    }}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </td>
                <td className="px-3 py-2" style={{ color: "var(--text-secondary)" }}>{s.infraName}</td>
                <td className="px-3 py-2" style={{ color: "var(--text-secondary)" }}>{s.coqueName}</td>
                <td className="px-3 py-2" style={{ color: "var(--text-secondary)" }}>{s.armeName}</td>
                <td className="px-3 py-2" style={{ color: "var(--text-secondary)" }}>{s.bouclierName}</td>
                <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-primary)" }}>
                  {fmtNum(s.attaque)}
                </td>
                <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}>
                  {fmtNum(s.cadenceTir)}
                </td>
                <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-primary)" }}>
                  {fmtNum(s.blindage)}
                </td>
                <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-primary)" }}>
                  {fmtNum(s.pointsBouclier)}
                </td>
                <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}>
                  {fmtNum(s.fret)}
                </td>
                <td className="text-right px-3 py-2 font-semibold" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--accent)" }}>
                  {fmtNum(s.valeurRessources)}
                </td>
                <td className="text-right px-3 py-2">
                  <input
                    type="number"
                    min="0"
                    value={s.simQty}
                    onChange={(e) => {
                      const value = parseInt(e.target.value) || 0;
                      setSavedAttackShips((prev) =>
                        prev.map((x) => (x.id === s.id ? { ...x, simQty: value } : x))
                      );
                    }}
                    className="w-16 px-2 py-1 rounded text-xs outline-none text-right transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </td>
                <td className="px-3 py-2 min-w-[160px]">
                  <select
                    value={s.categoryId || ""}
                    onChange={(e) => assignShipCategory(s.id, e.target.value)}
                    className="w-full px-2 py-1.5 rounded-lg text-xs outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  >
                    <option value="">Sans affectation</option>
                    {shipCategories.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                </td>
                <td className="px-3 py-2">
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => startEditingShip(s)}
                      style={{ color: editingShipId === s.id ? "var(--accent)" : "#5A6673" }}
                      className="hover:opacity-80"
                      title="Modifier"
                    >
                      <Pencil size={13} />
                    </button>
                    <button
                      onClick={() =>
                        setSavedAttackShips((prev) => prev.filter((x) => x.id !== s.id))
                      }
                      style={{ color: "#5A6673" }}
                      className="hover:opacity-80"
                      title="Supprimer"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );

  // Rend la liste à cocher des vaisseaux (Comparateur de modèles) pour une liste
  // donnée de vaisseaux — utilisé pour "Sans affectation" et pour chaque catégorie.
  const renderShipSelectionList = (ships) => (
    <div className="space-y-2">
      {ships.map((s) => {
        const checked = selectedShipIds.includes(s.id);
        return (
          <label
            key={s.id}
            className="rounded p-3 flex items-start gap-3 cursor-pointer"
            style={{
              background: checked ? "rgba(79, 209, 197, 0.08)" : "var(--bg-surface)",
              border: checked ? "1px solid var(--accent)" : "1px solid var(--border)",
            }}
          >
            <input
              type="checkbox"
              checked={checked}
              onChange={() => toggleSelectedShip(s.id)}
              className="mt-0.5"
            />
            <div className="min-w-0">
              <p className="text-xs font-semibold" style={{ color: "var(--text-primary)" }}>
                {s.name || `${s.infraName} / ${s.armeName}`}{" "}
                <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>· {s.infraName}</span>
              </p>
              <p className="text-[11px] mt-0.5" style={{ color: "var(--text-secondary)" }}>
                {[s.coqueName, s.armeName, s.bouclierName].filter((c) => c && c !== "—").join("  +  ")}
              </p>
              <p className="text-[11px] mt-0.5" style={{ color: "var(--text-muted)", fontFamily: "'JetBrains Mono', monospace" }}>
                ATQ {fmtNum(s.attaque)} · CAD {fmtNum(s.cadenceTir)} · COQ{" "}
                {fmtNum(s.blindage)} · BOU{" "}
                {fmtNum(s.pointsBouclier)} · VIT{" "}
                {fmtNum(s.vitesse || 0)} · Val.{" "}
                {fmtNum(s.valeurRessources)}
              </p>
            </div>
          </label>
        );
      })}
    </div>
  );

  // Optimiseur par caractéristiques : cherche, parmi toutes les combinaisons de
  // composants de la bibliothèque, celle qui atteint les seuils minimums demandés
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
        {activeTab === "boosts" && (
          <>
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Pourcentages de recherche appliqués automatiquement partout dans l'outil, au-dessus
              des valeurs de base des composants. Le coût en ressources n'est jamais affecté,
              seules les performances le sont.
            </p>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                Boosts de flotte
              </h2>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Boost Attaque (%)
                  </label>
                  <input
                    type="number"
                    value={boostAttaque}
                    onChange={(e) => setBoostAttaque(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Boost Coques (blindage) (%)
                  </label>
                  <input
                    type="number"
                    value={boostBlindage}
                    onChange={(e) => setBoostBlindage(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Boost Bouclier (%)
                  </label>
                  <input
                    type="number"
                    value={boostBouclier}
                    onChange={(e) => setBoostBouclier(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Boost Vitesse (%)
                  </label>
                  <input
                    type="number"
                    value={boostVitesse}
                    onChange={(e) => setBoostVitesse(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
              </div>
            </section>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                Boosts de défenses
              </h2>
              <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                Arbre de recherche distinct — en combat, une défense reçoit un multiplicateur très
                inférieur à celui de la flotte.
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Déf. Attaque (%)
                  </label>
                  <input
                    type="number"
                    value={boostDefAttaque}
                    onChange={(e) => setBoostDefAttaque(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Déf. Structure (%)
                  </label>
                  <input
                    type="number"
                    value={boostDefStructure}
                    onChange={(e) => setBoostDefStructure(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Déf. Bouclier (%)
                  </label>
                  <input
                    type="number"
                    value={boostDefBouclier}
                    onChange={(e) => setBoostDefBouclier(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Remise construction (%)
                  </label>
                  <input
                    type="number"
                    value={remiseConstruction}
                    onChange={(e) => setRemiseConstruction(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                  <p className="text-[10px] mt-1" style={{ color: "var(--text-muted)" }}>
                    réduit le coût réel affiché en construction
                  </p>
                </div>
              </div>
            </section>

            <div className="flex items-center gap-3">
              <button
                onClick={saveBoosts}
                className="px-4 py-2 rounded-lg text-sm font-medium hover:opacity-90"
                style={{ background: "var(--accent)", color: "var(--bg-base)" }}
              >
                Enregistrer
              </button>
              {boostsSavedAt && (
                <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                  Enregistré à {new Date(boostsSavedAt).toLocaleTimeString()}
                </span>
              )}
            </div>
          </>
        )}

        {activeTab === "bibliotheque" && (
          <>
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Composants disponibles pour construire un vaisseau (infrastructure, coque,
              réacteur, arme, bouclier, personnel). Ces données sont utilisées par les autres
              onglets (concepteur, simulateur, comparateur).
            </p>

        {/* --- Bibliothèque --- */}
        <section
          className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
          style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
        >
          <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
            Bibliothèque de composants
          </h2>
          <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
            Les valeurs affichées ici sont les valeurs de base (sans boosts technologiques). Les
            boosts définis dans "Boosts technologiques" s'appliquent automatiquement dans tous
            les comparateurs et simulateurs de l'outil, mais pas dans cette liste.
          </p>

          {!loaded && (
            <p className="text-xs mb-3" style={{ color: "var(--text-muted)" }}>
              Chargement de ta bibliothèque sauvegardée…
            </p>
          )}
          {saveError && (
            <p className="text-xs mb-3" style={{ color: "var(--state-warn)" }}>
              {saveError}
            </p>
          )}

          <div className="flex flex-wrap gap-2 mb-3">
            {CATEGORIES.map((c) => (
              <button
                key={c.key}
                onClick={() => setForm({ ...emptyForm, category: c.key })}
                className="px-3 py-1.5 rounded text-xs font-medium transition-colors"
                style={{
                  background: form.category === c.key ? "var(--accent)" : "var(--bg-base)",
                  color: form.category === c.key ? "var(--bg-base)" : "var(--text-secondary)",
                  border: "1px solid var(--border-strong)",
                }}
              >
                {c.label}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-6 gap-3 mb-3">
            {form.category === "personnel" ? (
              <select
                value={form.personnelType}
                onChange={(e) => handleFormChange("personnelType", e.target.value)}
                className="col-span-2 sm:col-span-1 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                style={inputStyle}
              >
                {PERSONNEL_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            ) : (
              <input
                placeholder="Nom"
                value={form.name}
                onChange={(e) => handleFormChange("name", e.target.value)}
                className="col-span-2 sm:col-span-1 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                style={inputStyle}
              />
            )}
            <input
              placeholder="Fer"
              type="number"
              min="0"
              value={form.fer}
              onChange={(e) => handleFormChange("fer", e.target.value)}
              className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
              style={inputStyle}
            />
            <input
              placeholder="Cristal"
              type="number"
              min="0"
              value={form.cristal}
              onChange={(e) => handleFormChange("cristal", e.target.value)}
              className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
              style={inputStyle}
            />
            <input
              placeholder="Éther"
              type="number"
              min="0"
              value={form.ether}
              onChange={(e) => handleFormChange("ether", e.target.value)}
              className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
              style={inputStyle}
            />
            {form.category === "infrastructure" && (
              <>
                <input
                  placeholder="Volume total"
                  type="number"
                  min="0"
                  value={form.volume}
                  onChange={(e) => handleFormChange("volume", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  placeholder="Pilotes requis"
                  type="number"
                  min="0"
                  value={form.pilotesRequis}
                  onChange={(e) => handleFormChange("pilotesRequis", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  placeholder="Informaticiens requis"
                  type="number"
                  min="0"
                  value={form.informaticiensRequis}
                  onChange={(e) => handleFormChange("informaticiensRequis", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  placeholder="Techniciens requis"
                  type="number"
                  min="0"
                  value={form.techniciensRequis}
                  onChange={(e) => handleFormChange("techniciensRequis", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </>
            )}
            {form.category === "reacteur" && (
              <>
                <input
                  placeholder="Volume unitaire"
                  type="number"
                  min="0"
                  value={form.volume}
                  onChange={(e) => handleFormChange("volume", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  placeholder="Vitesse unitaire"
                  type="number"
                  min="0"
                  value={form.vitesse}
                  onChange={(e) => handleFormChange("vitesse", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </>
            )}
            {form.category === "coque" && (
              <input
                placeholder="Volume unitaire"
                type="number"
                min="0"
                value={form.volume}
                onChange={(e) => handleFormChange("volume", e.target.value)}
                className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                style={inputStyle}
              />
            )}
            {form.category === "coque" && (
              <input
                placeholder="Point de blindage"
                type="number"
                min="0"
                value={form.blindage}
                onChange={(e) => handleFormChange("blindage", e.target.value)}
                className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                style={inputStyle}
              />
            )}
            {form.category === "bouclier" && (
              <>
                <input
                  placeholder="Volume unitaire"
                  type="number"
                  min="0"
                  value={form.volume}
                  onChange={(e) => handleFormChange("volume", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  placeholder="Points de bouclier"
                  type="number"
                  min="0"
                  value={form.pointsBouclier}
                  onChange={(e) => handleFormChange("pointsBouclier", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </>
            )}
            {form.category === "arme" && (
              <>
                <input
                  placeholder="Volume unitaire"
                  type="number"
                  min="0"
                  value={form.volume}
                  onChange={(e) => handleFormChange("volume", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  placeholder="Attaque"
                  type="number"
                  min="0"
                  value={form.attaque}
                  onChange={(e) => handleFormChange("attaque", e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </>
            )}
          </div>

          {error && (
            <p className="text-xs mb-2" style={{ color: "var(--state-warn)" }}>
              {error}
            </p>
          )}

          <button
            onClick={addComponent}
            className="flex items-center gap-2 px-4 py-2 rounded text-sm font-medium hover:opacity-90"
            style={{ background: "var(--accent)", color: "var(--bg-base)" }}
          >
            <Plus size={16} />
            Ajouter à la bibliothèque
          </button>
          {library.length > 0 && (
            <button
              onClick={() => {
                setLibrary([]);
                try {
                  localStorage.removeItem("ship-library");
                } catch (err) {
                  // rien à faire si la clé n'existe pas déjà
                }
              }}
              className="ml-2 px-4 py-2 rounded-lg text-sm font-medium transition-opacity hover:opacity-90"
              style={{ background: "var(--border-strong)", color: "var(--state-warn)", border: "1px solid var(--border-strong)" }}
            >
              Vider la bibliothèque
            </button>
          )}
          <button
            onClick={() =>
              setLibrary((prev) => {
                const existingKey = new Set(prev.map((c) => `${c.category}::${c.name}`));
                const toAdd = SEED_LIBRARY_FULL.filter(
                  (s) => !existingKey.has(`${s.category}::${s.name}`)
                ).map((s, idx) => ({ ...s, id: Date.now() + idx }));
                return [...prev, ...toAdd];
              })
            }
            className="ml-2 px-4 py-2 rounded-lg text-sm font-medium transition-opacity hover:opacity-90"
            style={{ background: "var(--border-strong)", color: "var(--accent)", border: "1px solid var(--border-strong)" }}
          >
            Recharger les composants par défaut
          </button>
          <button
            onClick={exportLibrary}
            disabled={library.length === 0}
            className="ml-2 px-4 py-2 rounded text-sm font-medium hover:opacity-90 disabled:opacity-40"
            style={{ background: "var(--border-strong)", color: "var(--accent)", border: "1px solid var(--border-strong)" }}
          >
            Exporter (sauvegarde)
          </button>
          <button
            onClick={triggerImport}
            className="ml-2 px-4 py-2 rounded-lg text-sm font-medium transition-opacity hover:opacity-90"
            style={{ background: "var(--border-strong)", color: "var(--accent)", border: "1px solid var(--border-strong)" }}
          >
            Importer (restaurer)
          </button>
          <input
            ref={importInputRef}
            type="file"
            accept="application/json"
            onChange={handleImportFile}
            style={{ display: "none" }}
          />
          {importError && (
            <p className="text-xs mt-2" style={{ color: "var(--state-warn)" }}>
              {importError}
            </p>
          )}
          {importSuccess && (
            <p className="text-xs mt-2" style={{ color: "var(--accent)" }}>
              {importSuccess}
            </p>
          )}

          {/* Library listing */}
          {library.length > 0 && (
            <div className="mt-5 space-y-4">
              {CATEGORIES.filter((c) => library.filter((i) => i.category === c.key).length > 0).map((c) => (
                <div key={c.key}>
                  <p
                    className="text-xs uppercase tracking-wide mb-1.5"
                    style={{ color: "var(--text-muted)", fontFamily: "'JetBrains Mono', monospace" }}
                  >
                    {c.label}
                  </p>
                  <div className="space-y-1">
                    {library.filter((i) => i.category === c.key).map((item) => (
                      <div
                        key={item.id}
                        className="flex items-center justify-between px-3 py-2 rounded-lg text-xs"
                        style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                      >
                        <span style={{ color: "var(--text-primary)" }}>{item.name}</span>
                        <div
                          className="flex items-center gap-3"
                          style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}
                        >
                          <span>
                            {fmtNum(item.fer)}F / {fmtNum(item.cristal)}C / {fmtNum(item.ether)}É
                          </span>
                          <span>coût: {fmtNum(item.cost, 1)}</span>
                          {item.volume !== null && <span>vol: {fmtNum(item.volume)}</span>}
                          {item.vitesse !== null && <span>vitesse: {fmtNum(item.vitesse)}</span>}
                          {item.blindage !== null && <span>blindage: {fmtNum(item.blindage)}</span>}
                          {item.attaque !== null && <span>attaque: {fmtNum(item.attaque)}</span>}
                          {item.pointsBouclier !== null && (
                            <span>points bouclier: {fmtNum(item.pointsBouclier)}</span>
                          )}
                          {item.personnelRequis !== null && (
                            <span>
                              pers: {item.personnelRequis.pilote}P /{" "}
                              {item.personnelRequis.informaticien}I /{" "}
                              {item.personnelRequis.technicien}T
                            </span>
                          )}
                          <button
                            onClick={() => removeComponent(item.id)}
                            style={{ color: "#5A6673" }}
                            className="hover:opacity-80"
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
          </>
        )}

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
                Remplis d'abord la bibliothèque de composants.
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

                      <div className="flex flex-wrap items-center gap-2 mt-4">
                        <input
                          type="text"
                          placeholder="Nom du vaisseau"
                          value={manualSaveName}
                          onChange={(e) => setManualSaveName(e.target.value)}
                          className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                          style={inputStyle}
                        />
                        <button
                          onClick={() => {
                            setSavedAttackShips((prev) => [
                              ...prev,
                              {
                                id: Date.now(),
                                name: manualSaveName.trim(),
                                infraId: build.infraId,
                                coqueId: build.coqueId,
                                coqueQty: build.coqueQty,
                                reacteurId: build.reacteurId,
                                reacteurQty: build.reacteurQty,
                                armeId: build.armeId,
                                armeQty: build.armeQty,
                                bouclierId: build.bouclierId,
                                bouclierQty: build.bouclierQty,
                                infraName: infra.name,
                                coqueName: coque ? `${coque.name} ×${build.coqueQty}` : "—",
                                armeName: arme ? `${arme.name} ×${build.armeQty}` : "—",
                                bouclierName: bouclier ? `${bouclier.name} ×${build.bouclierQty}` : "—",
                                attaque,
                                cadenceTir: cadence,
                                blindage,
                                pointsBouclier,
                                vitesse,
                                fret,
                                valeurRessources,
                                fer,
                                cristal,
                                ether,
                                simQty: 0,
                              },
                            ]);
                            setManualSaveName("");
                          }}
                          disabled={volumeUsed > infra.volume || pointsBouclier > blindage}
                          className="px-4 py-2 rounded text-sm font-medium hover:opacity-90 disabled:opacity-40"
                          style={{ background: "var(--border-strong)", color: "#8AB8D6", border: "1px solid var(--border-strong)" }}
                        >
                          Enregistrer ce vaisseau
                        </button>
                      </div>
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
              L'outil teste toutes les combinaisons de composants de la bibliothèque et retourne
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
                Remplis d'abord la bibliothèque de composants (une infrastructure, une coque, un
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
                Aucune configuration de la bibliothèque n'atteint ces seuils (essaie de réduire un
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
                    <input
                      type="text"
                      placeholder="Nom du vaisseau"
                      value={optSaveName}
                      onChange={(e) => setOptSaveName(e.target.value)}
                      className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                    <button
                      onClick={() => {
                        setSavedAttackShips((prev) => [
                          ...prev,
                          {
                            id: Date.now(),
                            name: optSaveName.trim(),
                            infraId: r.infra.id,
                            coqueId: r.coque.id,
                            coqueQty: r.coqueQty,
                            reacteurId: r.reacteur.id,
                            reacteurQty: r.reacteurQty,
                            armeId: r.arme.id,
                            armeQty: r.armeQty,
                            bouclierId: r.bouclier ? r.bouclier.id : "",
                            bouclierQty: r.bouclierQty,
                            infraName: r.infra.name,
                            coqueName: `${r.coque.name} ×${r.coqueQty}`,
                            armeName: `${r.arme.name} ×${r.armeQty}`,
                            bouclierName: r.bouclier ? `${r.bouclier.name} ×${r.bouclierQty}` : "—",
                            attaque: r.attaque,
                            cadenceTir: r.cadence,
                            blindage: r.blindage,
                            pointsBouclier: r.pointsBouclier,
                            vitesse: r.vitesse,
                            fret: r.fret,
                            valeurRessources: r.valeurRessources,
                            fer: r.fer,
                            cristal: r.cristal,
                            ether: r.ether,
                            simQty: 0,
                          },
                        ]);
                        setOptSaveName("");
                      }}
                      className="px-4 py-2 rounded text-sm font-medium hover:opacity-90"
                      style={{ background: "var(--border-strong)", color: "#8AB8D6", border: "1px solid var(--border-strong)" }}
                    >
                      Enregistrer ce vaisseau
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
              combinaisons de la bibliothèque, écarte celles qui dépassent le budget ou n'atteignent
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
                Remplis d'abord la bibliothèque de composants (une infrastructure, une coque, un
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
                Aucune configuration de la bibliothèque ne respecte à la fois le budget ressources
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
                    <input
                      type="text"
                      placeholder="Nom du vaisseau"
                      value={budgetSaveName}
                      onChange={(e) => setBudgetSaveName(e.target.value)}
                      className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                    <button
                      onClick={() => {
                        setSavedAttackShips((prev) => [
                          ...prev,
                          {
                            id: Date.now(),
                            name: budgetSaveName.trim(),
                            infraId: r.infra.id,
                            coqueId: r.coque.id,
                            coqueQty: r.coqueQty,
                            reacteurId: r.reacteur.id,
                            reacteurQty: r.reacteurQty,
                            armeId: r.arme.id,
                            armeQty: r.armeQty,
                            bouclierId: r.bouclier ? r.bouclier.id : "",
                            bouclierQty: r.bouclierQty,
                            infraName: r.infra.name,
                            coqueName: `${r.coque.name} ×${r.coqueQty}`,
                            armeName: `${r.arme.name} ×${r.armeQty}`,
                            bouclierName: r.bouclier ? `${r.bouclier.name} ×${r.bouclierQty}` : "—",
                            attaque: r.attaque,
                            cadenceTir: r.cadence,
                            blindage: r.blindage,
                            pointsBouclier: r.pointsBouclier,
                            vitesse: r.vitesse,
                            fret: r.fret,
                            valeurRessources: r.valeurRessources,
                            fer: r.fer,
                            cristal: r.cristal,
                            ether: r.ether,
                            simQty: 0,
                          },
                        ]);
                        setBudgetSaveName("");
                      }}
                      className="px-4 py-2 rounded text-sm font-medium hover:opacity-90"
                      style={{ background: "var(--border-strong)", color: "#8AB8D6", border: "1px solid var(--border-strong)" }}
                    >
                      Enregistrer ce vaisseau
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
              choisis le critère à maximiser. L'outil teste toutes les combinaisons valides de la
              bibliothèque et affiche les 10 meilleures selon ce critère — pas seulement la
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
                Remplis d'abord la bibliothèque de composants (une infrastructure, une coque, un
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
                Aucune configuration de la bibliothèque n'atteint ces seuils (essaie de réduire un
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

        {activeTab === "vaisseaux" && (
          <>
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Tous les vaisseaux enregistrés depuis le Concepteur de vaisseau. Un vaisseau
              nouvellement enregistré apparaît d'abord dans "Sans affectation" ; affecte-le à une
              catégorie pour l'organiser. Une catégorie ne peut être supprimée que si elle est vide.
            </p>

            <div
              className="flex gap-1 mb-8 p-1 rounded-xl w-full overflow-x-auto"
              style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
            >
              <button
                onClick={() => setVaisseauxView("sans-affectation")}
                className="px-4 py-2 rounded-lg text-sm font-medium transition-all whitespace-nowrap"
                style={{
                  background: vaisseauxView === "sans-affectation" ? "var(--accent)" : "transparent",
                  color: vaisseauxView === "sans-affectation" ? "var(--bg-base)" : "var(--text-secondary)",
                }}
              >
                Sans affectation ({savedAttackShips.filter((s) => !s.categoryId).length})
              </button>
              {shipCategories.map((c) => {
                const count = savedAttackShips.filter((s) => String(s.categoryId) === String(c.id)).length;
                const active = vaisseauxView === c.id;
                return (
                  <button
                    key={c.id}
                    onClick={() => setVaisseauxView(c.id)}
                    className="px-4 py-2 rounded-lg text-sm font-medium transition-all whitespace-nowrap"
                    style={{
                      background: active ? "var(--accent)" : "transparent",
                      color: active ? "var(--bg-base)" : "var(--text-secondary)",
                    }}
                  >
                    {c.name} ({count})
                  </button>
                );
              })}
              <button
                onClick={() => setVaisseauxView("gestion")}
                className="px-4 py-2 rounded-lg text-sm font-medium transition-all whitespace-nowrap"
                style={{
                  background: vaisseauxView === "gestion" ? "var(--accent)" : "transparent",
                  color: vaisseauxView === "gestion" ? "var(--bg-base)" : "var(--text-secondary)",
                }}
              >
                + Catégories
              </button>
            </div>

            {vaisseauxView === "sans-affectation" && (
              <section
                className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
                style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
              >
                <div className="flex items-center justify-between mb-4">
                  <h2 className="text-xs font-bold tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                    Sans affectation ({savedAttackShips.filter((s) => !s.categoryId).length})
                  </h2>
                  {savedAttackShips.length > 0 && (
                    <button
                      onClick={() => setSavedAttackShips([])}
                      className="px-3 py-1.5 rounded-lg text-xs font-medium transition-opacity hover:opacity-90"
                      style={{ background: "var(--border-strong)", color: "var(--state-warn)", border: "1px solid var(--border-strong)" }}
                    >
                      Vider la bibliothèque
                    </button>
                  )}
                </div>

                {savedAttackShips.length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Aucun vaisseau enregistré pour l'instant. Enregistre un design depuis "Composants
                    manuels" ou "Optimisation par caractéristiques" dans le Concepteur de vaisseau.
                  </p>
                ) : savedAttackShips.filter((s) => !s.categoryId).length === 0 ? (
                  <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Tous les vaisseaux sont affectés à une catégorie.
                  </p>
                ) : (
                  renderShipsTable(savedAttackShips.filter((s) => !s.categoryId))
                )}

                <p className="text-[11px] mt-3" style={{ color: "var(--text-muted)" }}>
                  "Qté simulation" définit combien d'exemplaires de ce vaisseau seront envoyés dans
                  "notre flotte" lors du prochain calcul dans le Simulateur de combat.
                </p>
              </section>
            )}

            {vaisseauxView === "gestion" && (
              <section
                className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
                style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
              >
                <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                  Gérer les catégories
                </h2>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mb-3">
                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Nom
                    </label>
                    <input
                      type="text"
                      value={newCategoryName}
                      onChange={(e) => setNewCategoryName(e.target.value)}
                      placeholder="ex : Flotte principale"
                      className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Description
                    </label>
                    <input
                      type="text"
                      value={newCategoryDesc}
                      onChange={(e) => setNewCategoryDesc(e.target.value)}
                      placeholder="ex : Vaisseaux validés pour la production"
                      className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                      style={inputStyle}
                    />
                  </div>
                </div>
                <button
                  onClick={createShipCategory}
                  disabled={!newCategoryName.trim()}
                  className="px-4 py-2 rounded text-sm font-medium hover:opacity-90 disabled:opacity-40"
                  style={{ background: "var(--accent)", color: "var(--bg-base)" }}
                >
                  Créer la catégorie
                </button>

                {shipCategories.length === 0 ? (
                  <p className="text-xs mt-4" style={{ color: "var(--text-muted)" }}>
                    Aucune catégorie créée pour l'instant.
                  </p>
                ) : (
                  <div className="mt-5 space-y-2">
                    {shipCategories.map((c) => {
                      const shipsInCategory = savedAttackShips.filter((s) => String(s.categoryId) === String(c.id));
                      return (
                        <div
                          key={c.id}
                          className="rounded-xl p-4 flex items-start justify-between gap-3 flex-wrap"
                          style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                        >
                          <button
                            onClick={() => setVaisseauxView(c.id)}
                            className="min-w-0 text-left hover:opacity-80"
                          >
                            <p className="text-sm font-semibold" style={{ color: "var(--accent)" }}>
                              {c.name}{" "}
                              <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                                ({shipsInCategory.length})
                              </span>
                            </p>
                            {c.description && (
                              <p className="text-[11px] mt-0.5" style={{ color: "var(--text-secondary)" }}>
                                {c.description}
                              </p>
                            )}
                          </button>
                          <button
                            onClick={() => deleteShipCategory(c.id)}
                            disabled={shipsInCategory.length > 0}
                            title={
                              shipsInCategory.length > 0
                                ? "Réaffecte d'abord les vaisseaux de cette catégorie pour pouvoir la supprimer"
                                : "Supprimer la catégorie"
                            }
                            className="shrink-0 px-3 py-1.5 rounded-lg text-xs font-medium transition-opacity hover:opacity-90 disabled:opacity-30"
                            style={{ background: "var(--border-strong)", color: "var(--state-warn)", border: "1px solid var(--border-strong)" }}
                          >
                            Supprimer la catégorie
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            )}

            {shipCategories.map((c) => {
              if (vaisseauxView !== c.id) return null;
              const shipsInCategory = savedAttackShips.filter((s) => String(s.categoryId) === String(c.id));
              return (
                <section
                  key={c.id}
                  className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
                  style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
                >
                  <div className="flex items-start justify-between gap-3 mb-4 flex-wrap">
                    <div className="min-w-0">
                      <h2 className="text-xs font-bold tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                        {c.name} ({shipsInCategory.length})
                      </h2>
                      {c.description && (
                        <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
                          {c.description}
                        </p>
                      )}
                    </div>
                    <button
                      onClick={() => deleteShipCategory(c.id)}
                      disabled={shipsInCategory.length > 0}
                      title={
                        shipsInCategory.length > 0
                          ? "Réaffecte d'abord les vaisseaux de cette catégorie pour pouvoir la supprimer"
                          : "Supprimer la catégorie"
                      }
                      className="shrink-0 px-3 py-1.5 rounded-lg text-xs font-medium transition-opacity hover:opacity-90 disabled:opacity-30"
                      style={{ background: "var(--border-strong)", color: "var(--state-warn)", border: "1px solid var(--border-strong)" }}
                    >
                      Supprimer la catégorie
                    </button>
                  </div>

                  {shipsInCategory.length === 0 ? (
                    <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                      Aucun vaisseau affecté à cette catégorie. Affecte-en depuis "Sans affectation".
                    </p>
                  ) : (
                    renderShipsTable(shipsInCategory)
                  )}
                </section>
              );
            })}

            {editingShipId !== null && editBuild && (
              <section
                className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
                style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid var(--accent)" }}
              >
                <div className="flex items-center justify-between mb-4">
                  <h2 className="text-xs font-bold tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                    Modifier le vaisseau
                  </h2>
                  <button onClick={cancelEditingShip} style={{ color: "#5A6673" }} className="hover:opacity-80">
                    <X size={16} />
                  </button>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mb-5">
                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Infrastructure
                    </label>
                    <select
                      value={editBuild.infraId}
                      onChange={(e) => setEditBuild((b) => ({ ...b, infraId: e.target.value }))}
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

                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Coque
                    </label>
                    <div className="flex gap-2">
                      <select
                        value={editBuild.coqueId}
                        onChange={(e) => setEditBuild((b) => ({ ...b, coqueId: e.target.value }))}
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
                        value={editBuild.coqueQty}
                        onChange={(e) =>
                          setEditBuild((b) => ({ ...b, coqueQty: parseInt(e.target.value) || 1 }))
                        }
                        className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                        style={inputStyle}
                      />
                    </div>
                  </div>

                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Réacteur (max 2)
                    </label>
                    <div className="flex gap-2">
                      <select
                        value={editBuild.reacteurId}
                        onChange={(e) => setEditBuild((b) => ({ ...b, reacteurId: e.target.value }))}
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
                        value={editBuild.reacteurQty}
                        onChange={(e) =>
                          setEditBuild((b) => ({ ...b, reacteurQty: parseInt(e.target.value) }))
                        }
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
                      Arme
                    </label>
                    <div className="flex gap-2">
                      <select
                        value={editBuild.armeId}
                        onChange={(e) => setEditBuild((b) => ({ ...b, armeId: e.target.value }))}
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
                        value={editBuild.armeQty}
                        onChange={(e) =>
                          setEditBuild((b) => ({ ...b, armeQty: parseInt(e.target.value) || 1 }))
                        }
                        className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                        style={inputStyle}
                      />
                    </div>
                  </div>

                  <div>
                    <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                      Bouclier (optionnel)
                    </label>
                    <div className="flex gap-2">
                      <select
                        value={editBuild.bouclierId}
                        onChange={(e) =>
                          setEditBuild((b) => ({
                            ...b,
                            bouclierId: e.target.value,
                            bouclierQty: e.target.value ? Math.max(1, b.bouclierQty) : 0,
                          }))
                        }
                        className="flex-1 min-w-0 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                        style={inputStyle}
                      >
                        <option value="">Aucun</option>
                        {byCategory("bouclier").map((s2) => (
                          <option key={s2.id} value={s2.id}>
                            {s2.name} (vol. {fmtNum(s2.volume)})
                          </option>
                        ))}
                      </select>
                      <input
                        type="number"
                        min="0"
                        disabled={!editBuild.bouclierId}
                        value={editBuild.bouclierQty}
                        onChange={(e) =>
                          setEditBuild((b) => ({ ...b, bouclierQty: parseInt(e.target.value) || 0 }))
                        }
                        className="w-16 px-2 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40 disabled:opacity-40"
                        style={inputStyle}
                      />
                    </div>
                  </div>
                </div>

                {(() => {
                  const infra = editBuild.infraId ? findById(editBuild.infraId) : null;
                  if (!infra) {
                    return (
                      <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                        Choisis au moins une infrastructure pour voir les résultats.
                      </p>
                    );
                  }
                  const coque = editBuild.coqueId ? findById(editBuild.coqueId) : null;
                  const reacteur = editBuild.reacteurId ? findById(editBuild.reacteurId) : null;
                  const arme = editBuild.armeId ? findById(editBuild.armeId) : null;
                  const bouclier = editBuild.bouclierId ? findById(editBuild.bouclierId) : null;
                  const pilote = cheapestOfType("Pilote");
                  const informaticien = cheapestOfType("Informaticien");
                  const technicien = cheapestOfType("Technicien");
                  const pr = infra.personnelRequis || { pilote: 0, informaticien: 0, technicien: 0 };

                  const sum = (field) =>
                    (infra[field] || 0) +
                    (coque ? (coque[field] || 0) * editBuild.coqueQty : 0) +
                    (reacteur ? (reacteur[field] || 0) * editBuild.reacteurQty : 0) +
                    (arme ? (arme[field] || 0) * editBuild.armeQty : 0) +
                    (bouclier ? (bouclier[field] || 0) * editBuild.bouclierQty : 0) +
                    (pilote ? (pilote[field] || 0) * pr.pilote : 0) +
                    (informaticien ? (informaticien[field] || 0) * pr.informaticien : 0) +
                    (technicien ? (technicien[field] || 0) * pr.technicien : 0);

                  const fer = sum("fer");
                  const cristal = sum("cristal");
                  const ether = sum("ether");
                  const valeurRessources = fer * 1 + cristal * 1.5 + ether * 3;

                  const volumeUsed =
                    (coque ? coque.volume * editBuild.coqueQty : 0) +
                    (reacteur ? reacteur.volume * editBuild.reacteurQty : 0) +
                    (arme ? arme.volume * editBuild.armeQty : 0) +
                    (bouclier ? bouclier.volume * editBuild.bouclierQty : 0);
                  const fret = infra.volume - volumeUsed;

                  const attaque = arme ? arme.attaque * editBuild.armeQty : 0;
                  const cadence = editBuild.armeQty;
                  const blindage = coque ? coque.blindage * editBuild.coqueQty : 0;
                  const pointsBouclier = bouclier ? bouclier.pointsBouclier * editBuild.bouclierQty : 0;
                  const vitesse = reacteur ? reacteur.vitesse * editBuild.reacteurQty : 0;

                  const volumeDepasse = volumeUsed > infra.volume;
                  const bouclierDepasse = pointsBouclier > blindage;

                  return (
                    <>
                      <div
                        className="grid grid-cols-2 sm:grid-cols-6 gap-4 text-xs rounded p-4 mb-4"
                        style={{
                          fontFamily: "'JetBrains Mono', monospace",
                          background: volumeDepasse ? "rgba(224, 120, 86, 0.08)" : "var(--bg-surface)",
                          border: volumeDepasse ? "1px solid var(--state-warn)" : "1px solid var(--border)",
                        }}
                      >
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Attaque</p>
                          <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(attaque)}</p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Blindage</p>
                          <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(blindage)}</p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Bouclier</p>
                          <p style={{ color: "var(--text-primary)", fontSize: 15 }}>{fmtNum(pointsBouclier)}</p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Fret</p>
                          <p style={{ color: volumeDepasse ? "var(--state-warn)" : "var(--text-primary)", fontSize: 15 }}>
                            {fmtNum(fret)}
                          </p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Vitesse</p>
                          <p style={{ color: "#8AB8D6", fontSize: 15, fontWeight: 600 }}>{fmtNum(vitesse)}</p>
                        </div>
                        <div>
                          <p style={{ color: "var(--text-muted)" }}>Valeur ressources</p>
                          <p style={{ color: "var(--accent)", fontSize: 15, fontWeight: 600 }}>
                            {fmtNum(valeurRessources)}
                          </p>
                        </div>
                      </div>

                      {volumeDepasse && (
                        <p className="text-xs mb-3" style={{ color: "var(--state-warn)" }}>
                          Volume dépassé : cette configuration ne tient pas dans l'infrastructure
                          choisie.
                        </p>
                      )}
                      {bouclierDepasse && (
                        <p className="text-xs mb-3" style={{ color: "var(--state-warn)" }}>
                          Bouclier supérieur au blindage : règle de conception invalide.
                        </p>
                      )}

                      <div className="flex flex-wrap gap-3">
                        <button
                          onClick={() => {
                            setSavedAttackShips((prev) =>
                              prev.map((x) =>
                                x.id === editingShipId
                                  ? {
                                      ...x,
                                      infraId: editBuild.infraId,
                                      coqueId: editBuild.coqueId,
                                      coqueQty: editBuild.coqueQty,
                                      reacteurId: editBuild.reacteurId,
                                      reacteurQty: editBuild.reacteurQty,
                                      armeId: editBuild.armeId,
                                      armeQty: editBuild.armeQty,
                                      bouclierId: editBuild.bouclierId,
                                      bouclierQty: editBuild.bouclierQty,
                                      infraName: infra.name,
                                      coqueName: coque ? `${coque.name} ×${editBuild.coqueQty}` : "—",
                                      armeName: arme ? `${arme.name} ×${editBuild.armeQty}` : "—",
                                      bouclierName: bouclier ? `${bouclier.name} ×${editBuild.bouclierQty}` : "—",
                                      attaque,
                                      cadenceTir: cadence,
                                      blindage,
                                      pointsBouclier,
                                      vitesse,
                                      fret,
                                      valeurRessources,
                                      fer,
                                      cristal,
                                      ether,
                                    }
                                  : x
                              )
                            );
                            cancelEditingShip();
                          }}
                          disabled={volumeDepasse || bouclierDepasse}
                          className="px-4 py-2 rounded text-sm font-medium hover:opacity-90 disabled:opacity-40"
                          style={{ background: "var(--accent)", color: "var(--bg-base)" }}
                        >
                          Enregistrer
                        </button>
                        <button
                          onClick={cancelEditingShip}
                          className="px-4 py-2 rounded text-sm font-medium hover:opacity-90"
                          style={{ background: "var(--border-strong)", color: "var(--text-secondary)", border: "1px solid var(--border-strong)" }}
                        >
                          Annuler
                        </button>
                      </div>
                    </>
                  );
                })()}
              </section>
            )}
          </>
        )}

        {activeTab === "combat" && (
          <>
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Section en cours de refonte — utilise pour l'instant la flotte définie dans l'onglet
              "Concepteur de vaisseau" (section "Simulation de flotte d'attaque", quantités &gt;
              0) contre une flotte ennemie hypothétique que tu définis ci-dessous.
            </p>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                Simulateur de combat (Monte-Carlo)
              </h2>

              <p className="text-xs mb-2" style={{ color: "var(--text-muted)" }}>
                Flotte ennemie (hypothèse) :
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-6 gap-2 mb-3">
                <input
                  type="text"
                  placeholder="Nom"
                  value={enemyRowName}
                  onChange={(e) => setEnemyRowName(e.target.value)}
                  className="col-span-2 sm:col-span-1 px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  type="number"
                  min="0"
                  placeholder="Attaque"
                  value={enemyRowAttaque}
                  onChange={(e) => setEnemyRowAttaque(e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  type="number"
                  min="0"
                  placeholder="Cadence (déf. 1)"
                  value={enemyRowCadenceTir}
                  onChange={(e) => setEnemyRowCadenceTir(e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  type="number"
                  min="0"
                  placeholder="Blindage"
                  value={enemyRowBlindage}
                  onChange={(e) => setEnemyRowBlindage(e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  type="number"
                  min="0"
                  placeholder="Bouclier"
                  value={enemyRowBouclier}
                  onChange={(e) => setEnemyRowBouclier(e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
                <input
                  type="number"
                  min="1"
                  placeholder="Quantité"
                  value={enemyRowQty}
                  onChange={(e) => setEnemyRowQty(e.target.value)}
                  className="px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <button
                onClick={addEnemyRow}
                className="px-3 py-2 rounded text-sm font-medium mb-4"
                style={{ background: "var(--border-strong)", color: "var(--accent)", border: "1px solid var(--border-strong)" }}
              >
                Ajouter à la flotte ennemie
              </button>

              {enemyComposition.length > 0 && (
                <div className="mb-4 space-y-1">
                  {enemyComposition.map((r) => (
                    <div
                      key={r.id}
                      className="flex items-center justify-between px-3 py-2 rounded-lg text-xs"
                      style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                    >
                      <span style={{ color: "var(--text-primary)" }}>
                        {r.name} × {fmtNum(r.qty)} (Atq {fmtNum(r.attaque)}, cadence {fmtNum(r.cadenceTir)}, Blindage{" "}
                        {fmtNum(r.blindage)}, Bouclier {fmtNum(r.bouclier)})
                      </span>
                      <button
                        onClick={() => removeEnemyRow(r.id)}
                        style={{ color: "#5A6673" }}
                        className="hover:opacity-80"
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  ))}
                </div>
              )}

              <button
                onClick={runBattleSim}
                disabled={battleRunning}
                className="px-4 py-2 rounded text-sm font-medium hover:opacity-90 disabled:opacity-50 mb-4"
                style={{ background: "var(--accent)", color: "var(--bg-base)" }}
              >
                {battleRunning ? "Simulation en cours…" : "Simuler le combat (250 essais)"}
              </button>

              {battleResults && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <p className="text-xs font-semibold mb-2" style={{ color: "var(--accent)" }}>
                      Notre flotte
                    </p>
                    <div className="rounded-xl overflow-hidden border border-white/5" style={{ border: "1px solid var(--border-strong)" }}>
                      <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                        <thead>
                          <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
                            <th className="text-left px-3 py-2 font-medium">Type</th>
                            <th className="text-right px-3 py-2 font-medium">Envoyés</th>
                            <th className="text-right px-3 py-2 font-medium">Survivants</th>
                            <th className="text-right px-3 py-2 font-medium">% survie</th>
                          </tr>
                        </thead>
                        <tbody>
                          {battleResults.ours.map((r, i) => (
                            <tr key={i} style={{ borderTop: "1px solid var(--border)" }}>
                              <td className="px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.name}</td>
                              <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}>{fmtNum(r.qty)}</td>
                              <td className="text-right px-3 py-2 font-semibold" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--accent)" }}>{fmtNum(r.avgSurvivors, 1)}</td>
                              <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "#8AB8D6" }}>{fmtNum((r.avgSurvivors / r.qty) * 100, 1)}%</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                  <div>
                    <p className="text-xs font-semibold mb-2" style={{ color: "var(--state-warn)" }}>
                      Flotte ennemie
                    </p>
                    <div className="rounded-xl overflow-hidden border border-white/5" style={{ border: "1px solid var(--border-strong)" }}>
                      <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                        <thead>
                          <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
                            <th className="text-left px-3 py-2 font-medium">Type</th>
                            <th className="text-right px-3 py-2 font-medium">Envoyés</th>
                            <th className="text-right px-3 py-2 font-medium">Survivants</th>
                            <th className="text-right px-3 py-2 font-medium">% survie</th>
                          </tr>
                        </thead>
                        <tbody>
                          {battleResults.enemy.map((r, i) => (
                            <tr key={i} style={{ borderTop: "1px solid var(--border)" }}>
                              <td className="px-3 py-2" style={{ color: "var(--text-primary)" }}>{r.name}</td>
                              <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--text-secondary)" }}>{fmtNum(r.qty)}</td>
                              <td className="text-right px-3 py-2 font-semibold" style={{ fontFamily: "'JetBrains Mono', monospace", color: "var(--state-warn)" }}>{fmtNum(r.avgSurvivors, 1)}</td>
                              <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "#8AB8D6" }}>{fmtNum((r.avgSurvivors / r.qty) * 100, 1)}%</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>
              )}
            </section>
          </>
        )}

        {activeTab === "comparateur" && (
          <>
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Sélectionne des vaisseaux enregistrés dans la Bibliothèque de vaisseaux, puis
              compare-les sur les huit ratios. Les boosts de recherche sont déjà appliqués (ils
              l'étaient au moment de l'enregistrement du vaisseau).
            </p>

            <section className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20" style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}>
              <div className="flex items-center justify-between mb-4 flex-wrap gap-2">
                <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
                  Sélection ({selectedShipIds.length} / {savedAttackShips.length})
                </h2>
                <button
                  onClick={() => setAfficherComparatif((v) => !v)}
                  disabled={selectedShipIds.length < 1}
                  className="px-4 py-2 rounded text-sm font-medium hover:opacity-90 disabled:opacity-40"
                  style={{ background: "var(--accent)", color: "var(--bg-base)" }}
                >
                  {afficherComparatif ? "Masquer le comparatif" : "Comparer les modèles"}
                </button>
              </div>

              {savedAttackShips.length === 0 ? (
                <div className="text-center py-10 rounded-xl text-xs"
                  style={{ border: "1px dashed var(--border-strong)", color: "var(--text-muted)" }}>
                  Aucun vaisseau enregistré. Enregistre-en depuis "Composants manuels" ou
                  "Optimisation par caractéristiques" dans le Concepteur de vaisseau.
                </div>
              ) : (
                <>
                  <div
                    className="flex gap-1 mb-4 p-1 rounded-xl w-full overflow-x-auto"
                    style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                  >
                    <button
                      onClick={() => setComparateurView("sans-affectation")}
                      className="px-4 py-2 rounded-lg text-sm font-medium transition-all whitespace-nowrap"
                      style={{
                        background: comparateurView === "sans-affectation" ? "var(--accent)" : "transparent",
                        color: comparateurView === "sans-affectation" ? "var(--bg-base)" : "var(--text-secondary)",
                      }}
                    >
                      Sans affectation ({savedAttackShips.filter((s) => !s.categoryId).length})
                    </button>
                    {shipCategories.map((c) => {
                      const count = savedAttackShips.filter((s) => String(s.categoryId) === String(c.id)).length;
                      const active = comparateurView === c.id;
                      return (
                        <button
                          key={c.id}
                          onClick={() => setComparateurView(c.id)}
                          className="px-4 py-2 rounded-lg text-sm font-medium transition-all whitespace-nowrap"
                          style={{
                            background: active ? "var(--accent)" : "transparent",
                            color: active ? "var(--bg-base)" : "var(--text-secondary)",
                          }}
                        >
                          {c.name} ({count})
                        </button>
                      );
                    })}
                  </div>

                  {(() => {
                    const shipsInView =
                      comparateurView === "sans-affectation"
                        ? savedAttackShips.filter((s) => !s.categoryId)
                        : savedAttackShips.filter((s) => String(s.categoryId) === String(comparateurView));
                    return shipsInView.length === 0 ? (
                      <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                        {comparateurView === "sans-affectation"
                          ? "Tous les vaisseaux sont affectés à une catégorie."
                          : "Aucun vaisseau affecté à cette catégorie."}
                      </p>
                    ) : (
                      renderShipSelectionList(shipsInView)
                    );
                  })()}
                </>
              )}
            </section>

            {afficherComparatif && modelesCalcules.length > 0 && (
              <section className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20" style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}>
                <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                  Comparatif
                </h2>
                <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                  La meilleure valeur de chaque ratio est surlignée. Pour le coût par tir et le
                  coût par cible, le plus bas gagne ; pour les autres, le plus haut.
                </p>
                {(() => {
                  const L = modelesCalcules;
                  const best = {
                    degatsParRessource: Math.max(...L.map((m) => m.degatsParRessource)),
                    coutParTir: Math.min(...L.filter((m) => m.coutParTir !== null).map((m) => m.coutParTir)),
                    pvParRessource: Math.max(...L.map((m) => m.pvParRessource)),
                    coutParCible: Math.min(...L.map((m) => m.coutParCible)),
                    vitesse: Math.max(...L.map((m) => m.vitesse)),
                    ratioCombat: Math.max(...L.map((m) => m.ratioCombat)),
                  };
                  const hl = (ok) => ({
                    color: ok ? "var(--accent)" : "var(--text-primary)",
                    fontWeight: ok ? 600 : 400,
                    fontFamily: "'JetBrains Mono', monospace",
                  });
                  return (
                    <div className="rounded-xl overflow-hidden border border-white/5" style={{ border: "1px solid var(--border-strong)" }}>
                      <div className="overflow-x-auto">
                        <table className="w-full text-xs" style={{ borderCollapse: "collapse" }}>
                          <thead>
                            <tr style={{ background: "var(--bg-surface)", color: "var(--text-secondary)" }}>
                              <th className="text-left px-3 py-2 font-medium">Modèle</th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="valeurRessources" align="right" /></th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="degatsParRessource" align="right" /></th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="coutParTir" align="right" /></th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="pvParRessource" align="right" /></th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="ratioBouclierCoque" align="right" /></th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="vitesseInfo" align="right" /></th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="ratioCombat" align="right" /></th>
                              <th className="text-right px-3 py-2 font-medium"><RatioLabel id="ratioEquilibre" align="right" /></th>
                            </tr>
                          </thead>
                          <tbody>
                            {L.map((m, i) => (
                              <tr key={m.id} style={{ background: i % 2 === 0 ? "var(--bg-surface)" : "var(--bg-elevated)", borderTop: "1px solid var(--border)" }}>
                                <td className="px-3 py-2" style={{ color: "var(--text-primary)" }}>{m.nom}</td>
                                <td className="text-right px-3 py-2" style={hl(m.valeurRessources === best.coutParCible)}>
                                  <CostBreakdown
                                    rowId={m.id}
                                    fer={m.fer}
                                    cristal={m.cristal}
                                    ether={m.ether}
                                    total={m.valeurRessources}
                                  />
                                </td>
                                <td className="text-right px-3 py-2" style={hl(m.degatsParRessource === best.degatsParRessource)}>
                                  {fmtNum(m.degatsParRessource, 3)}
                                </td>
                                <td className="text-right px-3 py-2" style={hl(m.coutParTir !== null && m.coutParTir === best.coutParTir)}>
                                  {m.coutParTir === null ? "—" : fmtNum(m.coutParTir)}
                                </td>
                                <td className="text-right px-3 py-2" style={hl(m.pvParRessource === best.pvParRessource)}>
                                  {fmtNum(m.pvParRessource, 4)}
                                </td>
                                <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace",
                                  color: m.ratioBouclierCoque === null ? "var(--text-muted)" : m.ratioBouclierCoque > 1 ? "var(--state-warn)" : "var(--text-primary)" }}>
                                  {m.ratioBouclierCoque === null ? "—" : fmtNum(m.ratioBouclierCoque, 2)}
                                </td>
                                <td className="text-right px-3 py-2" style={hl(m.vitesse === best.vitesse)}>
                                  {fmtNum(m.vitesse)}
                                </td>
                                <td className="text-right px-3 py-2" style={hl(m.ratioCombat === best.ratioCombat)}>
                                  {fmtNum(m.ratioCombat, 3)}
                                </td>
                                <td className="text-right px-3 py-2" style={{ fontFamily: "'JetBrains Mono', monospace", color: "#8AB8D6" }}>
                                  {m.ratioEquilibre === null ? "—" : fmtNum(m.ratioEquilibre, 2)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  );
                })()}
                <p className="text-[11px] mt-3" style={{ color: "var(--text-muted)" }}>
                  Un ratio bouclier/coque supérieur à 1 apparaît en rouge : le jeu refuse cette
                  configuration. Ratio combat = (attaque × survie) ÷ coût — un vaisseau sans
                  attaque ou sans survie y compte pour zéro, contrairement à une simple somme.
                  Équilibre = survie ÷ attaque : au-dessus de 1 le design penche vers la défense,
                  en dessous vers l'attaque — indicatif, pas un score à maximiser.
                </p>
              </section>
            )}
          </>
        )}

        {activeTab === "recyclage" && (() => {
          const fretUnitaire = parseFloat(recyclerFret) || 0;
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
                  Fret d'un recycleur
                </h2>
                <div className="max-w-xs">
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Fret unitaire
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={recyclerFret}
                    onChange={(e) => {
                      setRecyclerFret(e.target.value);
                      setRecycleResult(null);
                    }}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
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
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Renseigne d'abord ce que rapporte un seul coffre de chaque durée (fer, cristal,
              éther). Ces valeurs sont indépendantes les unes des autres et servent de base au
              calcul du nombre de coffres nécessaires, ajouté dans un second temps.
            </p>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                1. Rendement par coffre
              </h2>

              <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                Remplis uniquement le coffre 1h : les coffres 6h, 12h et 24h sont calculés
                automatiquement (valeur du coffre 1h × durée).
              </p>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {COFFRE_TYPES.map((c) => {
                  const isBase = c.key === "h1";
                  const computed = {
                    fer: (parseFloat(coffreValues.fer) || 0) * c.multiplier,
                    cristal: (parseFloat(coffreValues.cristal) || 0) * c.multiplier,
                    ether: (parseFloat(coffreValues.ether) || 0) * c.multiplier,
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

            <div className="flex items-center gap-3">
              <button
                onClick={saveCoffreValues}
                className="px-4 py-2 rounded-lg text-sm font-medium hover:opacity-90"
                style={{ background: "var(--accent)", color: "var(--bg-base)" }}
              >
                Enregistrer
              </button>
              {coffresSavedAt && (
                <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                  Enregistré à {new Date(coffresSavedAt).toLocaleTimeString()}
                </span>
              )}
            </div>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20 mt-8"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                2. Ressources souhaitées
              </h2>
              <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                Remplis une, deux ou les trois ressources selon ton besoin (laisse vide ce qui n'a
                pas d'importance).
              </p>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Fer souhaité
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={coffreObjectifFer}
                    onChange={(e) => setCoffreObjectifFer(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Cristal souhaité
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={coffreObjectifCristal}
                    onChange={(e) => setCoffreObjectifCristal(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                    style={inputStyle}
                  />
                </div>
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Éther souhaité
                  </label>
                  <input
                    type="number"
                    min="0"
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
                3. Mes données
              </h2>
              <p className="text-xs mb-4" style={{ color: "var(--text-muted)" }}>
                Ce que tu possèdes déjà : ressources en stock, coffres non ouverts, et échos
                disponibles. Le plan (partie 4) utilise en priorité ton stock, puis tes coffres,
                puis achète le reste avec tes échos.
              </p>

              <p className="text-[11px] uppercase tracking-wide mb-2" style={{ color: "var(--text-muted)" }}>
                Ressources déjà en stock
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-5">
                <div>
                  <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                    Fer
                  </label>
                  <input
                    type="number"
                    min="0"
                    value={coffreStockFer}
                    onChange={(e) => setCoffreStockFer(e.target.value)}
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
                    value={coffreStockCristal}
                    onChange={(e) => setCoffreStockCristal(e.target.value)}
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
                {COFFRE_TYPES.map((t) => (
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
                Rappel : les coffres 24h sont limités à {COFFRE_24H_CAP_JOUR} ouvertures par jour,
                tous usages confondus.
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

              {!coffrePlanResultat && (
                <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                  Renseigne au moins une ressource souhaitée (partie 2) pour voir le plan.
                </p>
              )}

              {coffrePlanResultat && (() => {
                const RES_LABELS = { fer: "Fer", cristal: "Cristal", ether: "Éther" };
                const { specified, resultatParRessource, totalEchosDepenses, succes, echosRestants } = coffrePlanResultat;
                return (
                  <>
                    <div
                      className="rounded-xl p-4 mb-5"
                      style={{
                        background: succes ? "rgba(79, 209, 197, 0.08)" : "rgba(224, 120, 86, 0.08)",
                        border: succes ? "1px solid var(--accent)" : "1px solid var(--state-warn)",
                      }}
                    >
                      <p className="text-sm font-semibold" style={{ color: succes ? "var(--accent)" : "var(--state-warn)" }}>
                        {succes
                          ? "Tu as assez pour atteindre ton objectif."
                          : "Pas assez, même en dépensant tous tes échos."}
                      </p>
                      {succes && (
                        <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
                          Échos dépensés au total : <strong style={{ color: "var(--text-primary)" }}>{fmtNum(totalEchosDepenses)}</strong>
                          {" · "}Échos restants : <strong style={{ color: "var(--text-primary)" }}>{fmtNum(echosRestants)}</strong>
                        </p>
                      )}
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      {specified.map((r) => {
                        const res = resultatParRessource[r];
                        return (
                          <div
                            key={r}
                            className="rounded-xl p-4"
                            style={{ background: "var(--bg-surface)", border: "1px solid var(--border)" }}
                          >
                            <p className="text-xs font-semibold mb-3" style={{ color: "var(--accent)" }}>
                              {RES_LABELS[r]}
                            </p>
                            <p className="text-[11px] mb-3" style={{ color: "var(--text-muted)", fontFamily: "'JetBrains Mono', monospace" }}>
                              Objectif {fmtNum(res.objectif)} − stock {fmtNum(res.stock)}
                            </p>

                            {res.utilisationCoffresPossedes.length > 0 && (
                              <div className="mb-2">
                                <p className="text-[11px] mb-1" style={{ color: "var(--text-secondary)" }}>Coffres possédés à utiliser</p>
                                <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs" style={{ fontFamily: "'JetBrains Mono', monospace" }}>
                                  {res.utilisationCoffresPossedes.map((u) => (
                                    <span key={u.key} style={{ color: "var(--text-primary)" }}>{fmtNum(u.qty)} × {u.label}</span>
                                  ))}
                                </div>
                              </div>
                            )}

                            {res.achats.length > 0 && (
                              <div className="mb-2">
                                <p className="text-[11px] mb-1" style={{ color: "var(--text-secondary)" }}>Coffres à acheter</p>
                                <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs" style={{ fontFamily: "'JetBrains Mono', monospace" }}>
                                  {res.achats.map((a) => (
                                    <span key={a.key} style={{ color: "#8AB8D6" }}>
                                      {fmtNum(a.qty)} × {a.label} ({fmtNum(a.coutEchos)} échos)
                                    </span>
                                  ))}
                                </div>
                              </div>
                            )}

                            {res.manquant > 0 ? (
                              <div className="mt-2 pt-2" style={{ borderTop: "1px solid var(--border)" }}>
                                <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                                  Ressource manquante : <strong>{fmtNum(res.manquant)}</strong>
                                </p>
                                {res.echosSupplementairesRequis !== null ? (
                                  <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
                                    Échos supplémentaires nécessaires :{" "}
                                    <strong style={{ color: "var(--text-primary)" }}>{fmtNum(res.echosSupplementairesRequis)}</strong>
                                    {" "}(via {res.dureeRecommandee})
                                  </p>
                                ) : (
                                  <p className="text-xs mt-1" style={{ color: "var(--text-secondary)" }}>
                                    Aucun coffre ne rapporte cette ressource.
                                  </p>
                                )}
                              </div>
                            ) : (
                              res.utilisationCoffresPossedes.length === 0 && res.achats.length === 0 && (
                                <p className="text-xs" style={{ color: "var(--accent)" }}>Stock déjà suffisant.</p>
                              )
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </>
                );
              })()}
            </section>
          </>
        )}

        {activeTab === "fretpillier" && (
          <>
            <p className="text-sm mb-10 leading-relaxed max-w-2xl" style={{ color: "var(--text-secondary)" }}>
              Renseigne d'abord le fret d'un Cargo, puis la quantité de chaque ressource à
              transporter depuis le pilier.
            </p>

            <section
              className="rounded-2xl p-6 mb-8 shadow-xl shadow-black/20"
              style={{ background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)", border: "1px solid rgba(255,255,255,0.06)" }}
            >
              <h2 className="text-xs font-bold mb-4 tracking-widest uppercase" style={{ color: "var(--accent)" }}>
                Fret du Cargo
              </h2>
              <div className="max-w-xs">
                <label className="text-xs block mb-1" style={{ color: "var(--text-muted)" }}>
                  Fret unitaire
                </label>
                <input
                  type="number"
                  min="0"
                  value={cargoFret}
                  onChange={(e) => setCargoFret(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg text-sm outline-none transition-shadow duration-150 focus:ring-2 focus:ring-[var(--accent)]/40"
                  style={inputStyle}
                />
              </div>
              <div className="flex items-center gap-3 mt-4">
                <button
                  onClick={saveCargoFret}
                  className="px-4 py-2 rounded-lg text-sm font-medium hover:opacity-90"
                  style={{ background: "var(--accent)", color: "var(--bg-base)" }}
                >
                  Enregistrer
                </button>
                {cargoFretSavedAt && (
                  <span className="text-xs" style={{ color: "var(--text-muted)" }}>
                    Enregistré à {new Date(cargoFretSavedAt).toLocaleTimeString()}
                  </span>
                )}
              </div>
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
                const fretUnitaire = parseFloat(cargoFret) || 0;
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
                      <p style={{ color: "var(--text-muted)" }}>Cargos nécessaires</p>
                      {fretUnitaire > 0 ? (
                        <p style={{ color: "var(--accent)", fontSize: 18, fontWeight: 700 }}>{fmtNum(nbCargos)}</p>
                      ) : (
                        <p className="text-xs" style={{ color: "var(--state-warn)" }}>
                          Renseigne le fret du Cargo ci-dessus pour voir le nombre de Cargos nécessaires.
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
