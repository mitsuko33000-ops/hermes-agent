# Obscura browser provider

[Obscura](https://github.com/h4ckf0r0day/obscura) est un moteur de navigateur
headless open-source écrit en Rust (embarque V8, parle le Chrome DevTools
Protocol). Il est intégré à Hermes comme **provider browser local** : Hermes
lance `obscura serve` et branche `agent-browser` sur le endpoint CDP en
`127.0.0.1`, exactement comme une session cloud — mais à coût quasi nul.

## Pourquoi Obscura plutôt que le Chromium local par défaut

| | Obscura | Chromium headless |
|---|---|---|
| RAM | ~30 Mo | 200+ Mo |
| Binaire | ~70 Mo | 300+ Mo |
| Démarrage à froid | ~85 ms | ~500 ms |
| Furtivité | intégrée (fingerprint randomisé, blocage trackers) | via flags/extensions |
| Dépendances | aucune (pas de Chrome ni Node) | Chromium + libs système |

## Installation

1. Récupérer le binaire `obscura` (release GitHub ou `cargo build`), le mettre
   sur le `PATH`, ou pointer `OBSCURA_BIN` sur son chemin complet.
2. Sélectionner le provider :
   - via `hermes setup` / `hermes tools`, **ou**
   - dans la config : `config["browser"]["cloud_provider"] = "obscura"`.

Vérification :

```bash
python -c "from tools.browser_providers.obscura import ObscuraProvider; \
print(ObscuraProvider().is_configured())"   # -> True si le binaire est trouvé
```

> Si le repo est installé en mode éditable (`pip install -e .`), aucune
> réinstallation n'est nécessaire après l'ajout du provider.

## Variables d'environnement

| Variable | Défaut | Rôle |
|---|---|---|
| `OBSCURA_BIN` | `obscura` | Chemin du binaire |
| `OBSCURA_PORT` | port libre auto | Force un port CDP fixe |
| `OBSCURA_STEALTH` | `true` | Passe `--stealth` à `obscura serve` |
| `OBSCURA_SERVE_ARGS` | — | Args supplémentaires (espace-séparés) |
| `OBSCURA_STARTUP_TIMEOUT` | `15` | Attente max (s) que le serveur CDP soit prêt |

## Fonctionnement interne

- `create_session(task_id)` : choisit un port libre, lance
  `obscura serve --port <port> [--stealth] [OBSCURA_SERVE_ARGS]`, attend que
  `http://127.0.0.1:<port>/json/version` renvoie un `webSocketDebuggerUrl`,
  puis retourne `cdp_url = http://127.0.0.1:<port>`. `browser_tool` résout
  ce endpoint de découverte en websocket CDP concret automatiquement.
- Le process est suivi dans un registre indexé par `session_id`.
- `close_session` / `emergency_cleanup` (atexit/signaux) terminent puis tuent
  le process — pas de fuite de session.
- Si Obscura échoue au lancement, `browser_tool` bascule automatiquement sur le
  Chromium local (`_create_local_session`) et marque la session `fallback_*`.

## Fichiers modifiés

- `tools/browser_providers/obscura.py` — nouveau provider.
- `tools/browser_tool.py` — import + entrée `"obscura"` dans `_PROVIDER_REGISTRY`.
