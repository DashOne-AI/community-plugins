---
name: free-local-storage
description: Ordena el espacio local de Claude Code en una Mac con un script que no gasta tokens. Libera disco, escribe handoffs redactados de chats archivados y revisa duplicados y links rotos en las carpetas de memoria. Borra worktrees de git sin uso y respaldados, node_modules de repos locales y caches de npm, pnpm, uv, Homebrew y Playwright. Mide VMs (Colima, OrbStack, Docker Desktop) y caches de apps, y para esos imprime el comando para que el usuario lo corra. Siempre muestra un dry-run primero y solo borra después de un sí. Solo sesiones locales. Usar cuando el usuario diga "clean my local", "free up space", "remove old worktrees", "disk is full", "limpia mi local", "libera espacio", "borra worktrees viejos", "borra los node_modules", "mi disco está lleno", "necesito X GB libres", "handoffs of my archived chats", "check my memory", "haz handoffs de mis chats archivados" o "revisa mi memoria". Para cerrar la sesión actual usar close-session.
argument-hint: "[--older-than DÍAS] [--target-free 40G]"
---

# Liberar espacio local

El script decide y borra; tú solo lo corres y transmites su salida. `SCRIPT` es `scripts/local_cleanup.py` en la carpeta de este skill. Usa siempre el timeout más largo: el scan puede tardar unos minutos.

## Pasos: dry-run → preguntar → aplicar

1. **Dry-run.** Corre `python3 SCRIPT scan`. Agrega `--older-than DÍAS`, `--root DIR` o `--target-free 40G` si el usuario los pidió (o dijo cuánto espacio necesita). Si mencionó node_modules, corre también `python3 SCRIPT node-modules`. Muestra la salida tal cual, con la ruta del reporte. No abras el reporte.
2. **Preguntar.** Di qué se borraría por nivel (tabla abajo). Los worktrees y node_modules se borran para siempre (las branches quedan; node_modules vuelve con `install`); los caches se vuelven a descargar. Espera un sí en esta conversación, posterior al dry-run. Si el usuario nombra solo una parte, corre solo esa.
3. **Aplicar** solo lo `auto` y lo que el usuario aprobó:
   - `python3 SCRIPT worktrees --apply --plan REPORTE`. La primera vez en una máquina agrega `--limit 1`, pide al usuario que confirme que la app de Claude abre una sesión, y luego córrelo sin el límite. Si se corta, córrelo otra vez con el mismo reporte.
   - `python3 SCRIPT caches --apply`.
   - `python3 SCRIPT node-modules --apply`. Con `--without-lockfile` incluye los que no tienen lockfile, solo si el usuario lo pide: al reinstalar pueden cambiar versiones.
   - Lo de nivel `user`: copia al usuario el comando exacto que imprimió el scan para que lo corra él. No lo corras tú.

   Transmite la salida, incluido lo que se quedó y por qué.

## Niveles de acción

| Nivel | Qué cubre | Quién lo corre |
|---|---|---|
| `auto` | Comandos nativos de caches: `npm cache clean --force`, `pnpm store prune`, `uv cache clean`, `brew cleanup --prune=all -s` (dry-run con `brew cleanup -n`), `npx --no-install playwright uninstall --all`. También worktrees y node_modules elegibles. | El script, después del sí. |
| `user` | Irreversible o con datos del usuario: VMs (`colima delete`, `docker system prune -a --volumes`), caches de apps en `~/Library/Caches` y `~/.cache` (top 10, marcados regenerables o "check first", y si la app está abierta). | El usuario. El script imprime el comando y nunca lo ejecuta. |
| `never` | Datos de la app de Claude (`~/Library/Application Support/Claude/**`, incluido `vm_bundles`), Downloads, Documents, Desktop, llaveros, perfiles de navegador (solo su carpeta Cache es `user`). | Nadie. |

`--target-free 40G` agrega una línea: si lo `auto` alcanza para llegar a esa meta, o qué acciones `user` hacen falta (las más grandes primero) y cuánto aporta cada una.

## Handoffs y memoria

- **Handoffs.** `python3 SCRIPT handoffs` (dry-run, solo conteos), muéstralo, pregunta y con un sí corre `python3 SCRIPT handoffs --apply`. Escribe `~/.claude/handoffs/<proyecto>/<fecha>-<slug>.md` por cada chat archivado (título, carpeta, branch, PRs, primer y último pedido, último wrap-up), redacta secretos, salta los que ya tienen nota y nunca cambia un transcript. No borra ni comprime chats.
- **Memoria.** `python3 SCRIPT memory`. Solo lee: notas duplicadas exactas, `[[links]]` sin resolver (pueden ser intencionales), entradas del índice sin archivo, notas que faltan en `MEMORY.md`. Sin hallazgos: termina, sin llamar a un modelo.
- **Fusionar memoria** (solo si el usuario lo pide, solo los archivos marcados, nunca entre perfiles): un subagente Haiku propone la fusión, muestra el diff, copia los originales a `~/.claude/local-cleanup/memory-backup-<timestamp>/` primero y escribe solo con un sí explícito.

## Lo que nunca hace

- Nunca fuerza el borrado de un worktree, nunca usa `rm` ni `git clean` sobre datos del usuario y nunca toca branches locales, tags, chats, npx ni la carpeta de datos de la app de Claude.
- Nunca ejecuta un comando de nivel `user` ni toca nada de nivel `never`. `inventory.py` solo mide.
- El único borrado directo es `deps_cleanup.py`, y solo sobre carpetas que se llaman exactamente `node_modules`, no son symlink, no están rastreadas por git, tienen lockfile (salvo `--without-lockfile`) y ningún proceso JavaScript corre en ese checkout ni las tiene abiertas.
- Conserva todo worktree bloqueado, en uso, manejado por la app o ligado a una sesión, reciente (14 días por defecto, mínimo 7), con cambios, a mitad de rebase, con submodules, con commits que no están en `origin` (un PR mergeado con ese head exacto cuenta) o con archivos ignorados que un build no recrea (`.env`, `Handoff.md`).
- Solo refresca branches de `origin` (`git fetch --prune` de `refs/remotes/origin`), nunca tags ni otras refs. Deja en paz los registros de worktrees que ya no existen.
- Si no puede leer el estado que necesita, no borra y sale con código 2. Repórtalo; no lo rodees ni borres a mano.

## Deshacer

El reporte de apply lista ruta, branch y SHA de cada worktree borrado: `git worktree add RUTA BRANCH` (o el SHA si no había branch). Después de una corrida interrumpida, revisa también `removing`. Los node_modules vuelven con el `install` del gestor de paquetes del repo.

## Sin Claude

Los mismos comandos funcionan en una terminal. `scan --root DIR` limita la búsqueda (repetible; por defecto home, dos niveles); `--older-than DÍAS` sube la edad mínima.
