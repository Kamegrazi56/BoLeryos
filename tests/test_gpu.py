"""Choix de la carte graphique du navigateur : ordre des candidats, vérification, secours et message d'erreur."""

import asyncio

from app import browser_host
from app.browser_host import BrowserHost
from app.config import load_settings
from app import gpu
from app.gpu import Candidat, EtatGpu, candidats, carte_valide, erreur_candidat, erreurs_utiles, nvidia_attendue


def _noms(mode: str, *, nvidia: bool, intel: bool) -> list[str]:
    return [c.nom for c in candidats(mode, nvidia=nvidia, intel=intel)]


def test_auto_tries_nvidia_then_intel_then_cpu():
    assert _noms("auto", nvidia=True, intel=True) == ["nvidia", "nvidia", "intel", "logiciel"]


def test_without_any_card_only_the_cpu_is_tried():
    assert _noms("auto", nvidia=False, intel=False) == ["logiciel"]


def test_forced_mode_keeps_the_cpu_as_last_resort():
    assert _noms("intel", nvidia=True, intel=True) == ["intel", "logiciel"]
    assert _noms("nvidia", nvidia=False, intel=False) == ["nvidia", "nvidia", "logiciel"]
    assert _noms("logiciel", nvidia=True, intel=True) == ["logiciel"]


def test_a_card_is_accepted_only_if_the_browser_really_draws_with_it():
    nvidia = Candidat("nvidia")
    assert carte_valide(nvidia, "ANGLE (NVIDIA Corporation, NVIDIA GeForce RTX 2060/PCIe/SSE2, OpenGL ES 3.2)")
    assert not carte_valide(nvidia, "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device), SwiftShader driver)")
    assert not carte_valide(nvidia, "")
    assert carte_valide(Candidat("logiciel"), "")


def test_nvidia_expected_from_the_runtime_variable():
    assert nvidia_attendue({"NVIDIA_VISIBLE_DEVICES": "all"})


def test_unknown_gpu_setting_falls_back_to_auto(monkeypatch):
    monkeypatch.setenv("GPU", "n'importe quoi")
    assert load_settings().gpu == "auto"
    monkeypatch.setenv("GPU", "Intel")
    assert load_settings().gpu == "intel"


def test_errors_of_the_card_finally_used_are_not_reported():
    etat = EtatGpu(mode="nvidia", erreurs=["NVIDIA : EGL en échec", "Intel : absente"])
    assert erreurs_utiles(etat) == ["Intel : absente"]
    etat = EtatGpu(mode="intel", erreurs=["NVIDIA : pilote en échec"])
    assert erreurs_utiles(etat) == ["NVIDIA : pilote en échec"]


def test_host_falls_back_and_keeps_the_nvidia_error(settings, monkeypatch):
    """NVIDIA en échec (lancement impossible) puis carte non reconnue : le navigateur démarre sur le processeur, l'erreur reste visible."""
    monkeypatch.setattr(browser_host, "candidats", lambda *a, **k: [Candidat("nvidia"), Candidat("intel"), Candidat("logiciel")])
    monkeypatch.setattr(browser_host, "diagnostic_nvidia", _fake_diag)
    original = BrowserHost._launch_browser

    async def launch(self, candidat):
        if candidat.nom == "nvidia":
            raise RuntimeError("libnvidia-egl introuvable\nsuite du journal")
        return await original(self, candidat)

    monkeypatch.setattr(BrowserHost, "_launch_browser", launch)

    async def scenario():
        host = BrowserHost(settings)
        try:
            await host.ensure()
            assert host.connected
            gpu = host.gpu.to_dict()
            assert gpu["mode"] == "logiciel" and gpu["libelle"].startswith("processeur")
            assert gpu["erreurs"][0] == "NVIDIA : libnvidia-egl introuvable"
            assert any(e.startswith("Intel") and "dessine avec" in e for e in gpu["erreurs"])
            assert gpu["erreurs"][-1] == "nvidia-smi : Failed to initialize NVML"
        finally:
            await host.shutdown()

    asyncio.run(scenario())


async def _fake_diag() -> str:
    return "nvidia-smi : Failed to initialize NVML"


def test_host_without_card_starts_directly_on_the_cpu(settings, monkeypatch):
    monkeypatch.setattr(browser_host, "nvidia_attendue", lambda: False)  # la machine de test peut avoir de vraies cartes
    monkeypatch.setattr(browser_host, "intel_possible", lambda: False)

    async def scenario():
        host = BrowserHost(settings)
        try:
            assert host.gpu.to_dict()["libelle"] == ""  # pas encore lancé : rien à afficher
            await host.ensure()
            assert host.gpu.mode == "logiciel" and host.gpu.erreurs == []
        finally:
            await host.shutdown()

    asyncio.run(scenario())


def test_nvidia_vulkan_is_tried_before_egl():
    options = [c.options for c in candidats("nvidia", nvidia=True, intel=False) if c.nom == "nvidia"]
    assert "--use-angle=vulkan" in options[0] and "--use-angle=gl-egl" in options[1]


def test_intel_error_names_the_closed_render_device(monkeypatch):
    monkeypatch.setattr(gpu, "rendu_inaccessible", lambda: ["/dev/dri/renderD129"])
    monkeypatch.setattr(gpu.glob, "glob", lambda _: ["/dev/dri/renderD129"])
    message = erreur_candidat(Candidat("intel"), "le navigateur dessine avec « llvmpipe »")
    assert message.startswith("Intel : ") and "renderD129 inaccessible" in message and "groupe « render »" in message
    assert "inaccessible" not in erreur_candidat(Candidat("nvidia"), "x")
