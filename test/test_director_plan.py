"""Structured script plan, literal prompts, and per-scene casting."""

from __future__ import annotations

import json
from pathlib import Path

from app.services import director_plan, director_script, director_projects
from test.test_director_script import BATMAN_TASK_SCRIPT


INSTITUTIONAL_SCRIPT = """# FLUUIX
### Las finanzas de tu empresa, sin fronteras.

**ESCENA 1 — EL MUNDO ACTUAL (0-10 segundos)**

Visual:
Una oficina corporativa. Un empresario revisa planillas, transferencias pendientes, múltiples cuentas bancarias. Un equipo financiero intenta coordinar pagos internacionales.

Cortes rápidos:
- Una transferencia internacional pendiente.
- Un proveedor esperando el pago.
- Un CFO revisando diferentes saldos.
- Una operación comercial detenida.

Voz en off:

"Tu empresa opera en un mundo global. Pero sus finanzas todavía funcionan como si las fronteras fueran un límite."

Texto en pantalla:
**Business moves fast. Finance should too.**

---

**ESCENA 2 — EL CAMBIO (10-20 segundos)**

Visual:
La cámara se aleja de la oficina. Aparece una red global de conexiones financieras. Ciudades, puertos, empresas y centros logísticos conectados mediante flujos digitales.

Voz en off:

"El dinero está cambiando. Las stablecoins están transformando la manera en que las empresas mueven, administran y utilizan su capital."

Texto:
**A new financial infrastructure.**

---

**ESCENA 3 — PRESENTACIÓN DE FLUUIX (20-30 segundos)**

Visual:
Aparece la interfaz de Fluuix. Un dashboard corporativo moderno. Saldos, operaciones, tesorería y diferentes unidades de negocio.

Voz en off:

"Fluuix conecta las finanzas de tu empresa con una nueva infraestructura financiera global."

Texto:
**Meet Fluuix.**

**Business Finance Infrastructure.**

---

**ESCENA 4 — QUÉ PUEDE HACER FLUUIX (30-55 segundos)**

Visual:
Secuencia dinámica de funcionalidades, representadas mediante la interfaz y situaciones reales.

1. TESORERÍA
Una empresa visualiza y administra sus posiciones financieras en diferentes monedas y stablecoins.

Voz:
"Gestioná tu tesorería y tus activos digitales desde un mismo lugar."

2. PAGOS INTERNACIONALES
Una empresa argentina paga a un proveedor en Europa. El flujo financiero conecta ambos países.

Voz:
"Mové valor internacionalmente utilizando nuevos rieles financieros."

3. FINANZAS CORPORATIVAS
Diferentes sucursales y unidades de negocio conectadas. Transferencias internas y administración de liquidez.

Voz:
"Coordiná fondos, pagos y operaciones entre las distintas unidades de tu negocio."

4. CAPITAL Y LIQUIDEZ
Facturas, activos y cuentas por cobrar se conectan con nuevas alternativas de financiamiento.

Voz:
"Transformá los activos de tu empresa en nuevas oportunidades de liquidez y crecimiento."

---

**ESCENA 5 — EL FUTURO (55-65 segundos)**

Visual:
Una red global de empresas conectadas. Puertos, fábricas, centros de distribución y oficinas. Todos integrados en una infraestructura financiera común.

Voz en off:

"Menos fronteras. Más control. Más posibilidades para hacer crecer tu negocio."

---

**ESCENA 6 — CIERRE (65-75 segundos)**

Visual:
Fondo oscuro. Logo FLUUIX iluminado. Animación sutil de conexiones digitales.

Voz en off:

"Fluuix. Las finanzas de tu empresa evolucionan."

Texto final:

**FLUUIX.COM**

Your Business. Your Money. Your Rules.

**The Future of Business Finance.**
"""


def test_batman_plan_does_not_speak_labels_and_has_literal_prompts():
    plan = director_plan.plan_from_regex(BATMAN_TASK_SCRIPT)
    assert len(plan["scenes"]) == 5
    names = {char["name"] for char in plan["characters"]}
    assert {"Arbolito", "Empresario", "Robin", "Batman"} <= names
    assert not any(director_plan.is_narrator(name) for name in names)
    spoken = director_plan.spoken_from_plan(plan).lower()
    assert "voz en off" not in spoken
    assert "arbolito:" not in spoken
    assert "los arbolitos" in spoken
    assert "encontrar a batman" in spoken
    terms = director_plan.terms_from_plan(plan)
    assert len(terms) == 5
    joined = " ".join(terms).lower()
    assert "batman" in joined or "robin" in joined or "arbolito" in joined
    assert "borderless" not in joined  # not the old generic keyword list
    for scene in plan["scenes"]:
        assert not director_plan.pulid_allowed(scene, {})


def test_pulid_only_when_cast_character_is_on_camera(monkeypatch):
    plan = director_plan.plan_from_regex(BATMAN_TASK_SCRIPT)

    class _Char:
        name = "Alex"
        slug = "alex-smoke"
        face_ref = "/tmp/does-not-need-to-exist.png"
        voice_ref = None

    monkeypatch.setattr(
        "app.services.director_characters.load_character",
        lambda slug: _Char() if slug == "alex-smoke" else None,
    )
    # Pretend the face file exists
    monkeypatch.setattr(Path, "is_file", lambda self: str(self).endswith("does-not-need-to-exist.png") or Path.exists(self))

    mapping = {"Batman": "alex-smoke"}
    allowed = [director_plan.pulid_allowed(scene, mapping) for scene in plan["scenes"]]
    on_cam = ["Batman" in (scene.get("characters_on_camera") or []) for scene in plan["scenes"]]
    assert any(allowed)
    assert allowed == on_cam
    # Unrelated leftover protagonist does not paint other scenes
    assert not director_plan.pulid_allowed(plan["scenes"][0], mapping)
    warning = director_plan.unused_protagonist_warning(["alex-smoke"], {})
    assert warning and "alex-smoke" in warning.lower() or "Alex" in (warning or "")
    assert director_plan.unused_protagonist_warning(["alex-smoke"], mapping) is None


def test_institutional_script_is_narration_only_and_has_six_scenes():
    plan = director_plan.plan_from_regex(INSTITUTIONAL_SCRIPT)
    assert len(plan["scenes"]) == 6
    spoken = director_plan.spoken_from_plan(plan)
    lowered = spoken.lower()
    for leak in ("voz en off", "visual:", "texto en pantalla", "texto final", "cortes rápidos", "escena 1"):
        assert leak not in lowered
    assert "2. PAGOS" not in spoken
    assert "Tu empresa opera" in spoken
    assert "FLUUIX.COM" not in spoken
    assert "The Future of Business Finance" not in spoken
    assert plan["characters"] == []
    prompts = " ".join(director_plan.terms_from_plan(plan)).lower()
    assert "oficina" in prompts or "corporativa" in prompts
    assert "dashboard" in prompts or "fluuix" in prompts or "logo" in prompts
    for scene in plan["scenes"]:
        assert not director_plan.pulid_allowed(scene, {})
        assert scene.get("prompt")


def test_llm_plan_is_merged_and_cached(tmp_path, monkeypatch):
    payload = {
        "language": "es",
        "characters": [{"name": "Batman", "visual": "dark cape and cowl"}],
        "scenes": [
            {
                "title": "Call",
                "setting": "a rainy Buenos Aires street",
                "visual": "a street money changer talks to a passerby",
                "characters_on_camera": ["Arbolito"],
                "speech": [
                    {"speaker": "Arbolito", "text": "¿Dólares? ¿USDT? ¿A cuánto necesitás?", "on_camera": True},
                    {"speaker": "NARRATOR", "text": "En una ciudad donde mover dinero internacionalmente puede ser más complicado que encontrar a Batman…", "on_camera": False},
                ],
                "onscreen_text": [],
            }
        ],
    }

    def fake_complete(prompt, **kwargs):
        return json.dumps(payload), "ollama", "fake"

    plan = director_plan.understand_script(
        BATMAN_TASK_SCRIPT,
        cache_dir=tmp_path,
        use_llm=True,
        complete=fake_complete,
    )
    assert plan["source"] == "llm"
    assert plan["characters"]
    # Missing regex lines were attached (merge keeps omitted speech)
    spoken = director_plan.spoken_from_plan(plan)
    assert "¿Dólares?" in spoken
    cached = director_plan.load_cached_plan(tmp_path, BATMAN_TASK_SCRIPT)
    assert cached and cached["script_hash"] == director_plan.script_hash(BATMAN_TASK_SCRIPT)

    # Second call with use_llm still hits cache and does not call complete
    calls = {"n": 0}

    def boom(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("should not be called")

    again = director_plan.understand_script(
        BATMAN_TASK_SCRIPT, cache_dir=tmp_path, use_llm=True, complete=boom
    )
    assert calls["n"] == 0
    assert again["script_hash"] == plan["script_hash"]


def test_voices_narrator_is_distinct_and_cast_uses_clone():
    es_narr = director_plan.voice_for_speaker("VOZ EN OFF", language="es", default=director_plan.DEFAULT_ES)
    es_default = director_plan.voice_for_speaker("Batman", language="es", default=director_plan.DEFAULT_ES)
    assert es_narr != es_default
    assert es_narr.startswith("es-AR")
    assert director_plan.is_narrator("Voz en off")
    assert director_plan.is_narrator("NARRATOR")
    assert not director_plan.is_narrator("Batman")


def test_character_for_scene_does_not_alternate():
    from app.services import director_characters
    from app.services.director_characters import Character

    chars = [Character(slug="alex-smoke", name="Alex")]
    assert director_characters.character_for_scene("a rainy street", 1, chars) is None
    assert director_characters.character_for_scene("[Batman] cave", 2, chars) is None


def test_project_persists_cast_mapping(tmp_path, monkeypatch):
    monkeypatch.setattr(director_projects, "projects_root", lambda: tmp_path)
    snapshot = director_projects.snapshot_from_settings(
        settings={"cast_mapping": {"Batman": "alex-smoke"}, "cast_mode": "generic", "protagonists": ""},
        script="Batman: hola",
    )
    assert snapshot["cast_mapping"]["Batman"] == "alex-smoke"
    created = director_projects.create_project("Cast Demo", snapshot)
    loaded = director_projects.load_project(created["slug"])
    assert loaded["cast_mapping"]["Batman"] == "alex-smoke"
