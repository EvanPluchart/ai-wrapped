# AI Wrapped

Le « Wrapped » de ton année avec l'IA : une story animée en 8 cartes, dans un seul fichier HTML,
générée depuis tes vraies données d'usage (Claude Code, omp, Codex, Gemini CLI, OpenCode, exports ChatGPT, claude.ai…),
sur toutes tes machines.

`spotify-wrapped` `claude-code` `omp` `oh-my-pi` `ccusage` `tokens` `llm` `dataviz` `python` `html` `year-in-review`

![Le total de l'année](docs/total.jpg)

| Ton année, jour par jour | Ton modèle de l'année |
| --- | --- |
| ![Calendrier](docs/calendrier.jpg) | ![Modèles](docs/modeles.jpg) |
| **Ton genre de l'année** | **En version mobile** |
| ![Genre](docs/genre.jpg) | <img src="docs/mobile.jpg" width="200" alt="Version mobile"> |

*Captures faites avec les données fictives de `demo/`.*

## Ce que ça raconte

- **Le total** : tokens traités, coût au tarif de l'API, en romans et en années de lecture.
- **Le calendrier** : chaque jour actif, ton record, ta plus longue série.
- **Les mois, les modèles, les heures** : quand tu bosses, et quel modèle a pris la relève de l'autre.
- **Tes agents** : Claude Code, omp (oh-my-pi), pi, Codex, Gemini CLI, OpenCode, Cline, sous-agents…
- **Ton genre** : Cache Wizard, Night Shipper, Weekend Warrior, Chef d'orchestre…

Bouton en haut à droite pour passer de la version PC à la version mobile. Flèches ou clic pour naviguer.

## Tester en 2 minutes

Il faut juste Python 3 : aucune dépendance à installer.

1. Cloner le dépôt :
   ```bash
   git clone https://github.com/EvanPluchart/ai-wrapped.git && cd ai-wrapped
   ```
2. Voir la démo, avec des données fictives :
   ```bash
   python3 wrapped.py build demo/usage-demo.json --out demo.html && open demo.html
   ```
   Sous Linux : `xdg-open demo.html`. Sous Windows : `start demo.html`.
3. Collecter tes vraies données :
   ```bash
   python3 wrapped.py collect
   ```
4. Générer ton wrap :
   ```bash
   python3 wrapped.py build && open wrapped.html
   ```

Tout reste sur ta machine : rien n'est envoyé nulle part. `data/` et `wrapped.html` sont ignorés par git.

## Plusieurs machines

Lance `python3 wrapped.py collect` sur chaque PC, puis copie les fichiers `data/usage-<machine>.json`
dans le dossier `data/` d'une seule machine, et lance `build` là-bas.

Recollecter une machine fusionne avec la collecte précédente : un jour déjà mesuré n'est jamais perdu.
Relance `collect` de temps en temps.

## Ajouter ChatGPT, claude.ai ou Gemini

```bash
python3 wrapped.py import ~/Downloads/export-chatgpt.zip
python3 wrapped.py build
```

- **ChatGPT** : Settings > Data controls > Export data.
- **claude.ai** : Settings > Privacy > Export data.
- **Gemini** : takeout.google.com > « Mon activité » > Applis Gemini, format JSON.

Ces exports ne contiennent pas de compteur de tokens : ils sont estimés à environ 4 caractères par token.
Ces importeurs n'ont été testés que sur des exemples, pas sur de vrais exports : ouvre une issue si l'un d'eux plante.

## Pourquoi ton année a l'air vide avec les autres outils

Claude Code supprime ses logs (`~/.claude/projects/*.jsonl`) au bout de 30 jours. ccusage lit ces mêmes
fichiers, donc il ne voit que le dernier mois. AI Wrapped va aussi chercher ce qui survit :

| Source | Contenu | Qualité |
| --- | --- | --- |
| `~/.claude/projects` et sessions Cowork | tokens exacts par réponse | mesuré |
| `~/.omp/agent/sessions`, `~/.pi/agent/sessions` | tokens exacts par réponse, sous-agents compris, heure de chaque prompt | mesuré |
| Codex, Gemini CLI, OpenCode, Cline, Roo, Kilo, Qwen, Hermes, Antigravity | tokens exacts par réponse | mesuré |
| `~/.claude/stats-cache.json` (cache de `/stats`) | entrée et sortie par jour et par modèle | reconstitué |
| `~/.claude/history.jsonl` | l'heure de chaque prompt, jamais purgé | sert à estimer les trous |
| Exports claude.ai, ChatGPT, Gemini | messages datés | estimé |

Les jours sans logs mais avec des prompts : tokens = prompts × médiane des tokens par prompt de l'année.
Seuls l'heure et l'identifiant de session des prompts sont lus, jamais leur texte.

**Pour ne plus rien perdre**, ajoute dans `~/.claude/settings.json` de chaque machine :

```json
"cleanupPeriodDays": 3650
```

## Ce qui reste impossible

- **Claude Code sur le web (cloud)** : aucun compteur local.
- **Ollama** : ni historique ni tokens dans les logs.

## Commandes

```bash
python3 wrapped.py collect [--year 2026]      # cette machine -> data/usage-<machine>.json
python3 wrapped.py import <fichier>           # export de chats (.zip ou .json)
python3 wrapped.py build [fichiers] [--out]   # data/*.json -> wrapped.html
python3 -m unittest test_wrapped              # tests
```

## Crédits

Basé sur [00j5y/aiwrapped](https://github.com/00j5y/aiwrapped) (MIT, voir `LICENSE-aiwrapped`) :
`collect.py` est leur collecteur, avec en plus les sessions Cowork de l'app Claude desktop.
