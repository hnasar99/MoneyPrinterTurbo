from app.services import director_script, script_language

BATMAN_TASK_SCRIPT = """Arbolito: ¿Dólares? ¿USDT? ¿A cuánto necesitás?
VOZ EN OFF: En una ciudad donde mover dinero internacionalmente puede ser más complicado que encontrar a Batman…

Empresario: Transferencia internacional, comisiones, demoras, intermediarios… ¡Alfred! ¿No hay una forma más rápida de hacer esto?

Robin: ¿Y ahora cómo pagamos al proveedor de afuera?
Batman: Con Fluuix, Robin.
Robin: ¿Y el SWIFT?
Batman: Robin… estamos en 2026.

VOZ EN OFF: Fluuix conecta empresas con una nueva infraestructura financiera: stablecoins, tesorería digital y pagos internacionales. Menos fricción. Más control. Nuevas posibilidades para operar globalmente.

Robin: Che, ¿y los arbolitos?
Batman: Que se actualicen.
VOZ EN OFF: Fluuix. Your business. Without financial borders. El futuro de las finanzas empresariales no necesita capa. Necesita infraestructura.
"""

BATMAN_TITLED = """[Escena 1: Buenos Aires de noche]
Arbolito: ¿Dólares? ¿USDT? ¿A cuánto necesitás?
VOZ EN OFF: En una ciudad donde mover dinero internacionalmente puede ser más complicado que encontrar a Batman…

[Escena 2: La batiseñal]
Empresario: Transferencia internacional, comisiones, demoras, intermediarios… ¡Alfred! ¿No hay una forma más rápida de hacer esto?

[Escena 3: La baticueva]
Robin: ¿Y ahora cómo pagamos al proveedor de afuera?
Batman: Con Fluuix, Robin.
Robin: ¿Y el SWIFT?
Batman: Robin… estamos en 2026.

[Escena 4: La solución]
VOZ EN OFF: Fluuix conecta empresas con una nueva infraestructura financiera.

[Escena 5: El remate]
Robin: Che, ¿y los arbolitos?
Batman: Que se actualicen.
VOZ EN OFF: Fluuix. Your business. Without financial borders.
"""

CINEMATIC = """# FLUUIX

**ESCENA 1 — EL MUNDO ACTUAL (0-10 segundos)**

Visual:
Una oficina corporativa. Un empresario revisa planillas, transferencias pendientes, múltiples cuentas bancarias.

Voz en off:

"Tu empresa opera en un mundo global. Pero sus finanzas todavía funcionan como si las fronteras fueran un límite."

Texto en pantalla:
**Business moves fast. Finance should too.**

---

**ESCENA 2 — EL CAMBIO (10-20 segundos)**

Visual:
La cámara se aleja de la oficina. Aparece una red global de conexiones financieras.

Voz en off:
El dinero está cambiando. Las stablecoins están transformando la manera en que las empresas mueven su capital.
"""


def test_batman_task_script_does_not_speak_labels():
    spoken = director_script.spoken_narration(BATMAN_TASK_SCRIPT)
    lowered = spoken.lower()
    assert "voz en off" not in lowered
    assert "arbolito:" not in lowered
    assert "los arbolitos" in lowered
    assert "empresario:" not in lowered
    assert "robin:" not in lowered
    assert "¿Dólares?" in spoken
    assert "encontrar a Batman" in spoken
    assert "Que se actualicen" in spoken
    assert "sin capa" in spoken or "infraestructura" in spoken
    # Five spoken scene blocks.
    assert spoken.count("\n\n") == 4
    # Language detection still sees Spanish.
    assert script_language.detect_script_language(BATMAN_TASK_SCRIPT) == "es"
    assert script_language.language_mismatch(
        BATMAN_TASK_SCRIPT, "en-AU-NatashaNeural-Female"
    ) == ("es", "en")


def test_titled_batman_script_keeps_visual_titles_for_prompts():
    scenes = director_script.parse_cinematic_script(BATMAN_TITLED)
    assert len(scenes) == 5
    assert "Buenos Aires de noche" in scenes[0]["title"]
    assert scenes[3]["speech"][0]["narration"] is True
    spoken = director_script.spoken_narration(BATMAN_TITLED)
    assert "Buenos Aires" not in spoken
    assert "La baticueva" not in spoken
    brief = director_script.prompt_seed(BATMAN_TITLED, 2, fallback="Fluuix payment")
    assert "baticueva" in brief.lower()
    assert "Robin" in brief or "Batman" in brief
    assert "Fluuix payment" in brief


def test_cinematic_format_splits_visual_speech_and_onscreen():
    scenes = director_script.parse_cinematic_script(CINEMATIC)
    assert len(scenes) == 2
    assert "oficina corporativa" in " ".join(scenes[0]["visual"]).lower()
    assert scenes[0]["speech"][0]["narration"] is True
    assert "Tu empresa opera en un mundo global" in scenes[0]["speech"][0]["text"]
    assert any("Business moves fast" in item for item in scenes[0]["onscreen"])
    spoken = director_script.spoken_narration(CINEMATIC)
    lowered = spoken.lower()
    assert "visual" not in lowered
    assert "voz en off" not in lowered
    assert "texto en pantalla" not in lowered
    assert "escena 1" not in lowered
    assert "0-10" not in spoken
    assert "Tu empresa opera" in spoken
    assert "Business moves fast" not in spoken
    assert "El dinero está cambiando" in spoken
    brief = director_script.visual_briefs(CINEMATIC)[0]
    assert "oficina" in brief.lower()
    assert "On-screen" in brief or "Business moves fast" in brief


def test_effective_language_respects_override():
    script = BATMAN_TASK_SCRIPT
    assert script_language.effective_language(script, "") == "es"
    assert script_language.effective_language(script, "es-AR") == "es"
    assert script_language.effective_language(script, "en-US") == "en"
    assert script_language.normalize_language_choice("es-ES") == "es"
