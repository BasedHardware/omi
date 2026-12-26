# Where the clips come from

Every file was converted to 16 kHz mono Opus, and the background sounds were cut to their first 12 seconds. In each
source folder the first file by name was taken, so none was picked for how it scores.

| Files | Source | Licence |
|---|---|---|
| `en-yes`, `en-no`, `en-stop` | Speech Commands, Pete Warden / Google: `yes/004ae714_nohash_0`, `no/012c8314_nohash_0`, `stop/012c8314_nohash_0` | CC BY 4.0 |
| `doing-the-dishes`, `dude-miaowing`, `exercise-bike`, `running-tap` | Speech Commands, `_background_noise_` | CC BY 4.0 |
| `es-hola`, `fr-bon`, `it-non`, `it-bene`, `ru-net`, `pl-tak`, `pl-nie` | Multilingual Spoken Words Corpus, MLCommons (cut from Mozilla Common Voice): `es_18327739`, `fr_17302215`, `it_17415807`, `it_17434140`, `ru_18853501`, `pl_20602812`, `pl_20589473` | CC BY 4.0 |
| all other words, and every `-whisper` | synthesised with `espeak-ng` 1.51 for this set | generated here |

The distant television plays `testing/pipeline_lab/speakers/fixtures/public-libri` (LibriSpeech, CC BY 4.0). Silence,
room noise, breathing, hum, keyboard and music are generated in `clips.py`.
