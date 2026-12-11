const SLUG = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/
const PR_URL = /github\.com\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/pull\/\d+/g

/** A `gh pr` command that creates, shows or changes one pull request. */
export const PR_COMMAND =
  /\bgh\s+pr\s+(?:create|view|merge|ready|close|reopen|edit|comment|checks|diff|review)\b/

/**
 * The repositories a `gh` command works on: its `-R`/`--repo owner/name`, and the
 * `repos/owner/name` of a `gh api` path. Lower case, each once. A bare name, a
 * URL or a placeholder is left out.
 */
export const reposFromCommand = (command: string): string[] => {
  const found = new Set<string>()
  const add = (value: string | undefined): void => {
    const slug = (value ?? '').replace(/^['"]|['"]$/g, '').replace(/\.git$/, '')
    if (SLUG.test(slug)) found.add(slug.toLowerCase())
  }
  for (const part of command.split(/&&|\|\||[;\n|]/)) {
    if (!/(?:^|\s)gh\s/.test(` ${part}`)) continue
    for (const hit of part.matchAll(/(?:^|\s)(?:-R|--repo)(?:=|\s+)(\S+)/g)) add(hit[1])
    if (/\bgh\s+api\b/.test(part)) {
      for (const hit of part.matchAll(/(?:^|[\s'"/])repos\/([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)/g)) {
        add(hit[1])
      }
    }
  }

  return [...found]
}

/** The repositories of the pull requests a text links to, lower case, each once. */
export const prReposIn = (text: string): string[] => {
  const found = new Set<string>()
  for (const hit of text.matchAll(PR_URL)) {
    const slug = (hit[1] ?? '').toLowerCase()
    if (SLUG.test(slug)) found.add(slug)
  }

  return [...found]
}
