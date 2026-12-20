// Moteur de combat et d'optimisation de flotte Aleryos : simulation Monte-Carlo,
// résolution du système linéaire pour l'optimiseur multi-types, filtre de Pareto.

export const WEIGHTS = { fer: 1, cristal: 1.5, ether: 3 };
export const weightedCost = (fer, cristal, ether) =>
  fer * WEIGHTS.fer + cristal * WEIGHTS.cristal + ether * WEIGHTS.ether;

// --- Utilitaires pour l'optimiseur de flotte multi-types ---

// Résout un système linéaire K×K par élimination de Gauss avec pivot partiel.
// Retourne null si le système est singulier (pas de solution unique).
function solveLinearSystem(A, b) {
  const n = A.length;
  const M = A.map((row, i) => [...row, b[i]]);
  for (let col = 0; col < n; col++) {
    let pivot = col;
    for (let r = col + 1; r < n; r++) {
      if (Math.abs(M[r][col]) > Math.abs(M[pivot][col])) pivot = r;
    }
    if (Math.abs(M[pivot][col]) < 1e-9) return null;
    [M[col], M[pivot]] = [M[pivot], M[col]];
    const div = M[col][col];
    for (let c = col; c <= n; c++) M[col][c] /= div;
    for (let r = 0; r < n; r++) {
      if (r === col) continue;
      const factor = M[r][col];
      if (factor === 0) continue;
      for (let c = col; c <= n; c++) M[r][c] -= factor * M[col][c];
    }
  }
  return M.map((row) => row[n]);
}

// Génère toutes les combinaisons de taille k parmi les indices [0..n-1].
export function combinationsOfIndices(n, k) {
  const results = [];
  const combo = [];
  function backtrack(start) {
    if (combo.length === k) {
      results.push([...combo]);
      return;
    }
    for (let i = start; i < n; i++) {
      combo.push(i);
      backtrack(i + 1);
      combo.pop();
    }
  }
  backtrack(0);
  return results;
}

// Filtre de Pareto sur (fret, attaque, valeurRessources) : garde uniquement les
// candidats non dominés (aucun autre candidat n'est à la fois >= en fret, >= en
// attaque et <= en coût, avec au moins une inégalité stricte).
export function paretoFilterCandidates(list) {
  const kept = [];
  for (let i = 0; i < list.length; i++) {
    const a = list[i];
    let dominated = false;
    for (let j = 0; j < list.length; j++) {
      if (i === j) continue;
      const b = list[j];
      const betterOrEqual =
        b.fret >= a.fret && b.attaque >= a.attaque && b.valeurRessources <= a.valeurRessources;
      const strictlyBetter =
        b.fret > a.fret || b.attaque > a.attaque || b.valeurRessources < a.valeurRessources;
      if (betterOrEqual && strictlyBetter) {
        dominated = true;
        break;
      }
    }
    if (!dominated) kept.push(a);
  }
  return kept;
}

// Pour un sous-ensemble de K types candidats et des cibles (fret, attaque, valeur
// ressources), trouve le sommet du polytope LP (solution continue) qui minimise le
// coût total tout en respectant les 3 contraintes >= cible. Retourne { qtys, cost }
// ou null si aucun sommet réalisable n'existe pour cette combinaison de types.
export function bestVertexForTypeSet(types, targets) {
  const K = types.length;
  const rows = [
    { coefs: types.map((t) => t.fret), target: targets.fret },
    { coefs: types.map((t) => t.attaque), target: targets.attaque },
    { coefs: types.map((t) => t.valeurRessources), target: targets.valeurRessources },
  ];
  // Tolérance relative à l'échelle des cibles (des millions), pour éviter que de
  // petites erreurs d'arrondi en virgule flottante ne faussent les tests de
  // faisabilité sur de grands nombres.
  const scale = Math.max(1, targets.fret, targets.attaque, targets.valeurRessources);
  const EPS = scale * 1e-9;
  // Tolérance plus large pour considérer deux coûts comme à égalité (départage
  // ensuite par le surplus le plus faible, pour un résultat stable et déterministe).
  const TIE_EPS = scale * 1e-6;

  // Chaque "contrainte" disponible pour être mise à l'égalité : les 3 cibles, puis
  // une contrainte n_i = 0 par type.
  const constraintCount = 3 + K;
  const combos = combinationsOfIndices(constraintCount, K);

  let best = null;
  for (const combo of combos) {
    const A = [];
    const b = [];
    for (const idx of combo) {
      if (idx < 3) {
        A.push(rows[idx].coefs);
        b.push(rows[idx].target);
      } else {
        const typeIdx = idx - 3;
        const rowZeros = new Array(K).fill(0);
        rowZeros[typeIdx] = 1;
        A.push(rowZeros);
        b.push(0);
      }
    }
    const sol = solveLinearSystem(A, b);
    if (!sol) continue;
    if (sol.some((v) => v < -EPS)) continue;
    const qtys = sol.map((v) => Math.max(0, v));
    const fretAchieved = types.reduce((s, t, i) => s + t.fret * qtys[i], 0);
    const attaqueAchieved = types.reduce((s, t, i) => s + t.attaque * qtys[i], 0);
    const valAchieved = types.reduce((s, t, i) => s + t.valeurRessources * qtys[i], 0);
    if (
      fretAchieved < targets.fret - EPS ||
      attaqueAchieved < targets.attaque - EPS ||
      valAchieved < targets.valeurRessources - EPS
    ) {
      continue;
    }
    const cost = valAchieved;
    // Surplus relatif (fret et attaque au-dessus de la cible) : sert de critère de
    // départage entre solutions à coût identique, pour éviter les résultats
    // arbitrairement différents entre deux appels équivalents.
    const waste =
      (targets.fret > 0 ? (fretAchieved - targets.fret) / targets.fret : 0) +
      (targets.attaque > 0 ? (attaqueAchieved - targets.attaque) / targets.attaque : 0);
    if (!best || cost < best.cost - TIE_EPS) {
      best = { qtys, cost, waste };
    } else if (Math.abs(cost - best.cost) <= TIE_EPS && waste < best.waste) {
      best = { qtys, cost, waste };
    }
  }
  return best;
}

// Simulation Monte-Carlo du combat (8 rounds, bouclier dégressif recalculé chaque
// round depuis sa valeur d'origine, ciblage aléatoire uniforme parmi les unités
// vivantes en début de round). Retourne, pour chaque type de défense de la
// composition testée, le nombre moyen de survivants après combat.
export function runDilutionSimulation(composition, damagePerRound, shotsPerRound, trials) {
  const SHIELD_DECAY = [1, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3];
  const dmgPerShot = shotsPerRound > 0 ? damagePerRound / shotsPerRound : 0;

  const unitTypeIndex = [];
  composition.forEach((c, ti) => {
    for (let i = 0; i < c.qty; i++) unitTypeIndex.push(ti);
  });
  const totalUnits = unitTypeIndex.length;
  const survivorSumPerType = new Array(composition.length).fill(0);

  if (totalUnits === 0 || dmgPerShot <= 0) {
    return composition.map((c) => ({ defense: c.defense, qty: c.qty, avgSurvivors: c.qty }));
  }

  for (let trial = 0; trial < trials; trial++) {
    const alive = new Array(totalUnits).fill(true);
    const structureRemaining = unitTypeIndex.map((ti) => composition[ti].defense.structure);
    let aliveCount = totalUnits;

    for (let round = 0; round < 8 && aliveCount > 0; round++) {
      const shieldRemaining = new Float64Array(totalUnits);
      const aliveIndices = [];
      for (let u = 0; u < totalUnits; u++) {
        if (alive[u]) {
          shieldRemaining[u] = composition[unitTypeIndex[u]].defense.bouclier * SHIELD_DECAY[round];
          aliveIndices.push(u);
        }
      }
      if (aliveIndices.length === 0) break;

      for (let s = 0; s < shotsPerRound; s++) {
        const target = aliveIndices[Math.floor(Math.random() * aliveIndices.length)];
        let dmg = dmgPerShot;
        if (shieldRemaining[target] > 0) {
          const absorbed = Math.min(shieldRemaining[target], dmg);
          shieldRemaining[target] -= absorbed;
          dmg -= absorbed;
        }
        if (dmg > 0) structureRemaining[target] -= dmg;
      }

      for (const u of aliveIndices) {
        if (structureRemaining[u] <= 0) {
          alive[u] = false;
          aliveCount--;
        }
      }
    }

    for (let u = 0; u < totalUnits; u++) {
      if (alive[u]) survivorSumPerType[unitTypeIndex[u]]++;
    }
  }

  return composition.map((c, ti) => ({
    defense: c.defense,
    qty: c.qty,
    avgSurvivors: survivorSumPerType[ti] / trials,
  }));
}

// Simulation Monte-Carlo bilatérale (flotte contre flotte) : les deux camps
// tirent chaque round selon leur cadence de tir (dégâts par tir = attaque totale
// ÷ cadence), ciblage aléatoire uniforme côté adverse, bouclier dégressif
// recalculé chaque round. Retourne les survivants moyens de chaque type, des deux
// côtés.
export function runFleetBattleSimulation(ourComposition, enemyComposition, trials) {
  const SHIELD_DECAY = [1, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3];

  const buildTypeIndex = (composition) => {
    const idx = [];
    composition.forEach((c, ti) => {
      for (let i = 0; i < c.qty; i++) idx.push(ti);
    });
    return idx;
  };

  const fireShots = (shooterAliveIdx, shooterComposition, shooterTypeIdx, targetAliveIdx, targetShield, targetStructure) => {
    for (const u of shooterAliveIdx) {
      const type = shooterComposition[shooterTypeIdx[u]];
      const shots = Math.max(1, Math.round(type.cadenceTir || 1));
      const dmgPerShot = (type.attaque || 0) / shots;
      if (dmgPerShot <= 0) continue;
      for (let s = 0; s < shots; s++) {
        if (targetAliveIdx.length === 0) break;
        const target = targetAliveIdx[Math.floor(Math.random() * targetAliveIdx.length)];
        let dmg = dmgPerShot;
        if (targetShield[target] > 0) {
          const absorbed = Math.min(targetShield[target], dmg);
          targetShield[target] -= absorbed;
          dmg -= absorbed;
        }
        if (dmg > 0) targetStructure[target] -= dmg;
      }
    }
  };

  const ourTypeIdx = buildTypeIndex(ourComposition);
  const enemyTypeIdx = buildTypeIndex(enemyComposition);
  const ourSurvivorSum = new Array(ourComposition.length).fill(0);
  const enemySurvivorSum = new Array(enemyComposition.length).fill(0);

  for (let trial = 0; trial < trials; trial++) {
    const ourAlive = new Array(ourTypeIdx.length).fill(true);
    const enemyAlive = new Array(enemyTypeIdx.length).fill(true);
    const ourStructure = ourTypeIdx.map((ti) => ourComposition[ti].blindage);
    const enemyStructure = enemyTypeIdx.map((ti) => enemyComposition[ti].blindage);
    let ourAliveCount = ourTypeIdx.length;
    let enemyAliveCount = enemyTypeIdx.length;

    for (let round = 0; round < 8 && ourAliveCount > 0 && enemyAliveCount > 0; round++) {
      const ourShield = new Float64Array(ourTypeIdx.length);
      const enemyShield = new Float64Array(enemyTypeIdx.length);
      const ourAliveIdx = [];
      const enemyAliveIdx = [];
      for (let u = 0; u < ourTypeIdx.length; u++) {
        if (ourAlive[u]) {
          ourShield[u] = ourComposition[ourTypeIdx[u]].bouclier * SHIELD_DECAY[round];
          ourAliveIdx.push(u);
        }
      }
      for (let u = 0; u < enemyTypeIdx.length; u++) {
        if (enemyAlive[u]) {
          enemyShield[u] = enemyComposition[enemyTypeIdx[u]].bouclier * SHIELD_DECAY[round];
          enemyAliveIdx.push(u);
        }
      }
      if (ourAliveIdx.length === 0 || enemyAliveIdx.length === 0) break;

      fireShots(ourAliveIdx, ourComposition, ourTypeIdx, enemyAliveIdx, enemyShield, enemyStructure);
      fireShots(enemyAliveIdx, enemyComposition, enemyTypeIdx, ourAliveIdx, ourShield, ourStructure);

      for (const u of ourAliveIdx) {
        if (ourStructure[u] <= 0) {
          ourAlive[u] = false;
          ourAliveCount--;
        }
      }
      for (const u of enemyAliveIdx) {
        if (enemyStructure[u] <= 0) {
          enemyAlive[u] = false;
          enemyAliveCount--;
        }
      }
    }

    for (let u = 0; u < ourTypeIdx.length; u++) if (ourAlive[u]) ourSurvivorSum[ourTypeIdx[u]]++;
    for (let u = 0; u < enemyTypeIdx.length; u++) if (enemyAlive[u]) enemySurvivorSum[enemyTypeIdx[u]]++;
  }

  return {
    ours: ourComposition.map((c, ti) => ({
      name: c.name,
      qty: c.qty,
      avgSurvivors: ourSurvivorSum[ti] / trials,
    })),
    enemy: enemyComposition.map((c, ti) => ({
      name: c.name,
      qty: c.qty,
      avgSurvivors: enemySurvivorSum[ti] / trials,
    })),
  };
}

// Évalue une composition contre une flotte ennemie et renvoie le taux de victoire
// (proportion de simulations où l'ennemi est entièrement détruit) ainsi que le
// taux de survie moyen de notre flotte. Sert de fonction d'évaluation pour la
// recherche inversée "quelle flotte bat cet adversaire au moindre coût".
export function evaluateFleetVsEnemy(ourComposition, enemyComposition, trials) {
  const SHIELD_DECAY = [1, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3];
  const buildTypeIndex = (composition) => {
    const idx = [];
    composition.forEach((c, ti) => {
      for (let i = 0; i < c.qty; i++) idx.push(ti);
    });
    return idx;
  };
  const fireShots = (shooterAliveIdx, comp, typeIdx, targetAliveIdx, targetShield, targetStructure) => {
    for (const u of shooterAliveIdx) {
      const type = comp[typeIdx[u]];
      const shots = Math.max(1, Math.round(type.cadenceTir || 1));
      const dmgPerShot = (type.attaque || 0) / shots;
      if (dmgPerShot <= 0) continue;
      for (let s = 0; s < shots; s++) {
        if (targetAliveIdx.length === 0) break;
        const target = targetAliveIdx[Math.floor(Math.random() * targetAliveIdx.length)];
        let dmg = dmgPerShot;
        if (targetShield[target] > 0) {
          const absorbed = Math.min(targetShield[target], dmg);
          targetShield[target] -= absorbed;
          dmg -= absorbed;
        }
        if (dmg > 0) targetStructure[target] -= dmg;
      }
    }
  };

  const ourTypeIdx = buildTypeIndex(ourComposition);
  const enemyTypeIdx = buildTypeIndex(enemyComposition);
  if (ourTypeIdx.length === 0) return { winRate: 0, ourSurvivalRate: 0 };

  let wins = 0;
  let ourSurvivorTotal = 0;

  for (let trial = 0; trial < trials; trial++) {
    const ourAlive = new Array(ourTypeIdx.length).fill(true);
    const enemyAlive = new Array(enemyTypeIdx.length).fill(true);
    const ourStructure = ourTypeIdx.map((ti) => ourComposition[ti].blindage);
    const enemyStructure = enemyTypeIdx.map((ti) => enemyComposition[ti].blindage);
    let ourAliveCount = ourTypeIdx.length;
    let enemyAliveCount = enemyTypeIdx.length;

    for (let round = 0; round < 8 && ourAliveCount > 0 && enemyAliveCount > 0; round++) {
      const ourShield = new Float64Array(ourTypeIdx.length);
      const enemyShield = new Float64Array(enemyTypeIdx.length);
      const ourAliveIdx = [];
      const enemyAliveIdx = [];
      for (let u = 0; u < ourTypeIdx.length; u++) {
        if (ourAlive[u]) {
          ourShield[u] = ourComposition[ourTypeIdx[u]].bouclier * SHIELD_DECAY[round];
          ourAliveIdx.push(u);
        }
      }
      for (let u = 0; u < enemyTypeIdx.length; u++) {
        if (enemyAlive[u]) {
          enemyShield[u] = enemyComposition[enemyTypeIdx[u]].bouclier * SHIELD_DECAY[round];
          enemyAliveIdx.push(u);
        }
      }
      if (ourAliveIdx.length === 0 || enemyAliveIdx.length === 0) break;

      fireShots(ourAliveIdx, ourComposition, ourTypeIdx, enemyAliveIdx, enemyShield, enemyStructure);
      fireShots(enemyAliveIdx, enemyComposition, enemyTypeIdx, ourAliveIdx, ourShield, ourStructure);

      for (const u of ourAliveIdx) if (ourStructure[u] <= 0) { ourAlive[u] = false; ourAliveCount--; }
      for (const u of enemyAliveIdx) if (enemyStructure[u] <= 0) { enemyAlive[u] = false; enemyAliveCount--; }
    }

    if (enemyAliveCount === 0 && ourAliveCount > 0) wins++;
    ourSurvivorTotal += ourAliveCount / ourTypeIdx.length;
  }

  return { winRate: wins / trials, ourSurvivalRate: ourSurvivorTotal / trials };
}
