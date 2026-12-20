import { useEffect, useMemo, useState } from "react";
import { MapPin, Plus, Search, Trash2, Users, X } from "lucide-react";

const STORAGE_KEY = "aleryos-player-coordinates";
const MAX_PLANETS = 13;
const panelStyle = {
  background: "linear-gradient(180deg, var(--bg-elevated) 0%, var(--bg-surface) 100%)",
  border: "1px solid rgba(255,255,255,0.06)",
};
const inputStyle = {
  background: "var(--bg-base)",
  border: "1px solid #26313D",
  color: "var(--text-primary)",
};

function formatCoordinate(value) {
  const digits = value.replace(/\D/g, "").slice(0, 7);
  if (digits.length <= 2) return digits;
  if (digits.length <= 5) return `${digits.slice(0, 2)}-${digits.slice(2)}`;
  return `${digits.slice(0, 2)}-${digits.slice(2, 5)}-${digits.slice(5)}`;
}

function readPlayers() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
    return Array.isArray(saved)
      ? saved.filter((player) => player && typeof player.name === "string" && Array.isArray(player.planets))
      : [];
  } catch {
    return [];
  }
}

export default function PlayerCoordinates() {
  const [players, setPlayers] = useState(readPlayers);
  const [playerName, setPlayerName] = useState("");
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [playerPendingDelete, setPlayerPendingDelete] = useState(null);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(players));
    } catch {
      setError("Enregistrement impossible dans le stockage du navigateur.");
    }
  }, [players]);

  const filteredPlayers = useMemo(() => {
    const normalizedQuery = query.trim().toLocaleLowerCase("fr");
    if (!normalizedQuery) return players;
    return players.filter((player) =>
      `${player.name} ${player.planets.join(" ")}`.toLocaleLowerCase("fr").includes(normalizedQuery),
    );
  }, [players, query]);

  const addPlayer = (event) => {
    event.preventDefault();
    const name = playerName.trim();
    if (!name) {
      setError("Saisis le nom du joueur.");
      return;
    }
    if (players.some((player) => player.name.toLocaleLowerCase("fr") === name.toLocaleLowerCase("fr"))) {
      setError("Ce joueur est déjà dans la liste.");
      return;
    }
    setPlayers((current) => [...current, { id: crypto.randomUUID(), name, planets: [""] }]);
    setPlayerName("");
    setError("");
  };

  const updatePlanet = (playerId, planetIndex, value) => {
    setPlayers((current) => current.map((player) => {
      if (player.id !== playerId) return player;
      const planets = [...player.planets];
      planets[planetIndex] = formatCoordinate(value);
      return { ...player, planets };
    }));
  };

  const addPlanet = (playerId) => {
    setPlayers((current) => current.map((player) => (
      player.id === playerId && player.planets.length < MAX_PLANETS
        ? { ...player, planets: [...player.planets, ""] }
        : player
    )));
  };

  const removePlanet = (playerId, planetIndex) => {
    setPlayers((current) => current.map((player) => {
      if (player.id !== playerId) return player;
      const planets = player.planets.filter((_, index) => index !== planetIndex);
      return { ...player, planets: planets.length ? planets : [""] };
    }));
  };

  const removePlayer = (playerId) => {
    setPlayers((current) => current.filter((player) => player.id !== playerId));
    setPlayerPendingDelete(null);
  };

  const coordinateCount = players.reduce(
    (total, player) => total + player.planets.filter((coordinate) => /^\d{2}-\d{3}-\d{2}$/.test(coordinate)).length,
    0,
  );

  return (
    <section>
      <div className="flex items-start gap-3 mb-8">
        <div className="flex items-center justify-center w-11 h-11 rounded-xl shrink-0" style={{ background: "rgba(79,209,197,0.10)", border: "1px solid rgba(79,209,197,0.25)" }}>
          <MapPin size={19} color="var(--accent)" />
        </div>
        <div>
          <h2 className="text-xl font-semibold" style={{ color: "#F2F5F7" }}>Coord. Joueurs</h2>
          <p className="text-sm mt-1" style={{ color: "var(--text-secondary)" }}>Retrouve les planètes de chaque joueur au format XX-XXX-XX.</p>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 mb-6">
        <div className="rounded-xl p-4" style={panelStyle}>
          <p className="text-xs uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>Joueurs</p>
          <p className="text-2xl font-semibold mt-1" style={{ color: "var(--text-primary)" }}>{players.length}</p>
        </div>
        <div className="rounded-xl p-4" style={panelStyle}>
          <p className="text-xs uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>Coordonnées valides</p>
          <p className="text-2xl font-semibold mt-1" style={{ color: "var(--accent)" }}>{coordinateCount}</p>
        </div>
      </div>

      <form onSubmit={addPlayer} className="rounded-2xl p-5 mb-5" style={panelStyle}>
        <label htmlFor="new-player" className="block text-sm font-medium mb-2" style={{ color: "#C7D0D8" }}>Ajouter un joueur</label>
        <div className="flex flex-col sm:flex-row gap-2">
          <input id="new-player" value={playerName} onChange={(event) => setPlayerName(event.target.value)} placeholder="Nom du joueur" className="flex-1 rounded-lg px-3 py-2.5 text-sm outline-none" style={inputStyle} maxLength={60} />
          <button type="submit" className="inline-flex items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold" style={{ background: "var(--accent)", color: "var(--bg-base)" }}><Plus size={16} /> Ajouter</button>
        </div>
        {error && <p role="alert" className="text-xs mt-2" style={{ color: "var(--state-warn)" }}>{error}</p>}
      </form>

      <div className="relative mb-4">
        <Search size={16} className="absolute left-3 top-3" color="var(--text-muted)" />
        <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Rechercher un joueur ou une coordonnée" aria-label="Rechercher un joueur ou une coordonnée" className="w-full rounded-lg pl-9 pr-3 py-2.5 text-sm outline-none" style={inputStyle} />
      </div>

      <div className="space-y-4">
        {filteredPlayers.map((player) => (
          <article key={player.id} className="rounded-2xl p-5" style={panelStyle}>
            <div className="flex items-center justify-between gap-3 mb-4">
              <h3 className="flex items-center gap-2 font-semibold" style={{ color: "var(--text-primary)" }}><Users size={16} color="var(--accent)" /> {player.name}</h3>
              {playerPendingDelete === player.id ? (
                <div className="flex items-center gap-2" role="group" aria-label={`Confirmer la suppression de ${player.name}`}>
                  <span className="text-xs" style={{ color: "var(--state-warn)" }}>Supprimer ce joueur et ses coordonnées ?</span>
                  <button type="button" onClick={() => setPlayerPendingDelete(null)} className="rounded-lg px-2.5 py-1.5 text-xs" style={{ background: "var(--border)", color: "#C7D0D8" }}>Annuler</button>
                  <button type="button" onClick={() => removePlayer(player.id)} className="rounded-lg px-2.5 py-1.5 text-xs font-semibold" style={{ background: "var(--state-warn)", color: "var(--bg-base)" }}>Supprimer</button>
                </div>
              ) : (
                <button type="button" onClick={() => setPlayerPendingDelete(player.id)} aria-label={`Supprimer ${player.name}`} title="Supprimer le joueur" className="rounded-lg p-2" style={{ color: "var(--text-secondary)" }}><Trash2 size={16} /></button>
              )}
            </div>
            <div className="space-y-2">
              {player.planets.map((coordinate, index) => {
                const invalid = coordinate.length > 0 && !/^\d{2}-\d{3}-\d{2}$/.test(coordinate);
                return (
                  <div key={`${player.id}-planet-${index}`} className="flex items-center gap-2">
                    <span className="w-24 shrink-0 text-xs" style={{ color: "var(--text-muted)" }}>Planète {index + 1}</span>
                    <input value={coordinate} onChange={(event) => updatePlanet(player.id, index, event.target.value)} placeholder="XX-XXX-XX" inputMode="numeric" aria-label={`Coordonnées de ${player.name}, planète ${index + 1}`} aria-invalid={invalid} maxLength={9} className="w-36 rounded-lg px-3 py-2 text-sm font-mono outline-none" style={{ ...inputStyle, borderColor: invalid ? "var(--state-warn)" : "#26313D" }} />
                    {invalid && <span className="text-xs" style={{ color: "var(--state-warn)" }}>Format incomplet</span>}
                    {player.planets.length > 1 && <button type="button" onClick={() => removePlanet(player.id, index)} aria-label={`Retirer la planète ${index + 1}`} className="rounded p-1" style={{ color: "var(--text-muted)" }}><X size={15} /></button>}
                  </div>
                );
              })}
            </div>
            <div className="flex items-center justify-between mt-4 pt-3" style={{ borderTop: "1px solid var(--border)" }}>
              <button type="button" onClick={() => addPlanet(player.id)} disabled={player.planets.length >= MAX_PLANETS} className="inline-flex items-center gap-1.5 text-xs font-medium disabled:opacity-40" style={{ color: "var(--accent)" }}><Plus size={14} /> Ajouter une planète</button>
              <span className="text-xs" style={{ color: "var(--text-muted)" }}>{player.planets.length}/{MAX_PLANETS}</span>
            </div>
          </article>
        ))}
        {filteredPlayers.length === 0 && (
          <div className="rounded-2xl p-8 text-center" style={panelStyle}>
            <Users size={24} className="mx-auto mb-3" color="#4B5967" />
            <p className="text-sm" style={{ color: "var(--text-secondary)" }}>{players.length ? "Aucun joueur ne correspond à la recherche." : "Aucun joueur recensé. Ajoute un joueur pour commencer."}</p>
          </div>
        )}
      </div>
    </section>
  );
}
