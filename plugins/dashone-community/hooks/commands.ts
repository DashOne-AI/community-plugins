/** One command of a shell line, with the here-documents it reads apart. */
export type Command = { text: string; heredocs: string }

/**
 * The commands a shell line runs. Text inside a quote or a here-document is
 * never taken for a command: a script that writes `git commit` into a file
 * commits nothing.
 */
export const commandsIn = (line: string): Command[] => {
  const all: Command[] = []
  let now: Command = { text: '', heredocs: '' }
  let quote = ''
  let waiting: { word: string; to: Command }[] = []
  const end = (): void => {
    // What may stand before a command: `(`, `then`, `do`, `VAR=x`.
    const text = now.text.replace(/^(?:\s|[({!]|(?:then|do|else|time)\s|\w+=(?:'[^']*'|"[^"]*"|[^\s'"]*)\s)+/, '')
    now.text = text
    if (text !== '') all.push(now)
    now = { text: '', heredocs: '' }
  }
  for (let at = 0; at < line.length; at += 1) {
    const char = line[at] ?? ''
    if (char === '\n' && waiting.length > 0) {
      for (const { word, to } of waiting) {
        const rest = line.slice(at + 1)
        const close = new RegExp(`^\\t*${word}[ \\t]*$`, 'm').exec(rest)
        const size = close === null ? rest.length : close.index
        to.heredocs += rest.slice(0, size)
        at += size + (close?.[0].length ?? 0) + 1
      }
      waiting = []
      if (quote === '') end()
      continue
    }
    const heredoc = quote === "'" ? null : /^<<-?\s*(['"]?)([A-Za-z_]\w*)\1/.exec(line.slice(at, at + 80))
    if (heredoc !== null && line[at - 1] !== '<') {
      waiting.push({ word: heredoc[2] ?? '', to: now })
      at += heredoc[0].length - 1
      continue
    }
    if (char === '\\' && quote !== "'") {
      now.text += line.slice(at, at + 2)
      at += 1
      continue
    }
    if (quote !== '') {
      if (char === quote) quote = ''
    } else if (char === "'" || char === '"') quote = char
    else if (char === '#' && /^$|\s$/.test(now.text)) {
      // A comment, to the end of its line.
      const stop = line.indexOf('\n', at)
      at = (stop === -1 ? line.length : stop) - 1
      continue
    } else if (char === '\n' || char === ';' || char === '|' || char === '&') {
      end()
      continue
    }
    now.text += char
  }
  end()

  return all
}

const COMMITS = /^git\s+(?:-C\s+(?:"[^"]*"|'[^']*'|\S+)\s+)?(?:commit|switch\s+-c|checkout\s+-b|worktree\s+add)\b/
const GH = /^gh\s+(?:pr\s+(?:create|merge)|issue\s+(?:create|edit|comment|close|reopen))\b/
const BODY = /\s(?:--body|-b|--comment|-c|--notes)(?:=|\s+)(?:"(?:\\.|[^"\\])*"|'[^']*'|\S+)/g

/**
 * What a shell line says of the work itself: commit messages, new branches,
 * and the titles of pull requests and issues. A body is left out: it names
 * other issues in passing.
 */
export const workSaidIn = (line: string): string =>
  commandsIn(line)
    .flatMap(({ text, heredocs }) =>
      COMMITS.test(text) ? [`${text}\n${heredocs}`] : GH.test(text) ? [text.replace(BODY, '')] : [],
    )
    .join('\n')

/** Whether the line itself files an issue with `gh`. */
export const isFilingIssue = (line: string): boolean =>
  commandsIn(line).some(one => /^gh\s+(?:issue\s+(?:create|edit)|api)\b/.test(one.text))
