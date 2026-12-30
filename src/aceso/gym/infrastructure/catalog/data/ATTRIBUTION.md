# Exercise catalog: attribution and licence

`exercises.json`, and the pictures listed in `images.json`, are an **adaptation** of
[open-exercises-3d](https://github.com/yupipi93/open-exercises-3d) 1.2.0. This adapted dataset is
published under
[Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/)
(full text in `licenses/CC-BY-SA-4.0.txt`). It comes without warranties, and neither
open-exercises-3d nor the authors below endorse Aceso.

This licence covers the catalog data and pictures only, not the rest of Aceso's code.

## Sources

| What | From | Licence |
|---|---|---|
| Collection, translations, some steps | [open-exercises-3d](https://github.com/yupipi93/open-exercises-3d) | CC BY-SA 4.0 |
| Names, descriptions, muscles, equipment | [wger](https://wger.de) contributors | CC BY-SA 4.0, CC BY-SA 3.0 or CC0 1.0, per text |
| Names, muscles, equipment | [Everkinetic](https://github.com/everkinetic/data), Greg Priday | CC BY-SA 4.0 |
| Steps of some exercises | [exercises-dataset](https://github.com/hasaneyldrm/exercises-dataset), Hasan Emir Yıldırım | MIT (`licenses/MIT-exercises-dataset.txt`) |
| Pictures, muscle estimates, some texts | gym-week, through open-exercises-3d | CC BY-SA 4.0 |
| Body in the pictures | [Z-Anatomy](https://github.com/Z-Anatomy/Models-of-human-anatomy), Gauthier Kervyn | CC BY-SA 4.0 |
| Scans under Z-Anatomy | [BodyParts3D](https://dbarchive.biosciencedbc.jp/en/bodyparts3d/desc.html), © The Database Center for Life Science | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

The author, licence and source of the Spanish name and instructions of each exercise are in its
`credits`, with the original work in `based_on` when the text is a translation or a rewrite.
Texts credited as CC BY-SA 3.0 stay under that licence (`licenses/CC-BY-SA-3.0.txt`), except the
names changed below, which are adaptations under CC BY-SA 4.0.

## Changes made for Aceso

- Only the Spanish and English names and the Spanish steps are kept. The steps are joined into
  one numbered text; an exercise without steps uses its Spanish description.
- Mobility exercises, and any without a muscle Aceso can represent, are left out.
- Muscles, equipment and movement kinds are mapped to Aceso's own, coarser categories: for
  example lats, upper back, lower back and traps become "back". Adductors, neck and shins are
  dropped. A few equipment values were corrected.
- Repeated or badly written names were changed. `NAME_OVERRIDES` in `../build.py` lists them all.
- The pictures (thumbnail, card, and animation or still) are copied without changes.

The catalog is general information about exercises, not medical advice.
