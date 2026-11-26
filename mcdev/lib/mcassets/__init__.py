"""
mcassets — генерация ассетов модов Minecraft 26.2 (плагин mcdev).

    import sys; sys.path.insert(0, r"<корень плагина mcdev>/lib")
    from mcassets import texture, sound, model

texture — пиксель-арт (ASCII-спрайты, шум, контур, тонировка, превью-лист);
sound   — синтез numpy → OGG (моно, пик 0.7, бесшовные циклы, заготовки ударов/взмахов/звона);
model   — items/*.json, модели предметов/блоков с явными UV, blockstates, sounds.json, lang.
Зависимости: Pillow, numpy, soundfile (pip install pillow numpy soundfile).
"""
