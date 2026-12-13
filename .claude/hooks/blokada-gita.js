// Ogólna blokada groźnych komend gita (hook PreToolUse dla Bash); ustępuje kopii .claude/hooks/blokada-gita.js w projekcie.
'use strict';
const fs = require('fs'),
  path = require('path');

function commands(src) {
  const out = [];
  let i = 0;
  function scan(stop) {
    let cmd = [],
      word = '',
      has = false,
      docs = [];
    const endWord = () => {
      if (has) cmd.push(word);
      word = '';
      has = false;
    };
    const endCmd = () => {
      endWord();
      if (cmd.length) out.push(cmd);
      cmd = [];
    };
    const sub = close => {
      scan(close);
      word += '…';
      has = true;
    };
    while (i < src.length) {
      const c = src[i];
      if (stop && c === stop) {
        i++;
        break;
      }
      if (c === '\\') {
        if (src[i + 1] !== '\n') {
          word += src[i + 1] || '';
          has = true;
        }
        i += 2;
      } else if (c === "'") {
        const e = src.indexOf("'", i + 1);
        word += src.slice(i + 1, e < 0 ? src.length : e);
        has = true;
        i = e < 0 ? src.length : e + 1;
      } else if (c === '"') {
        has = true;
        i++;
        while (i < src.length && src[i] !== '"') {
          if (src[i] === '\\') {
            word += src[i + 1] || '';
            i += 2;
          } else if (src[i] === '$' && src[i + 1] === '(') {
            i += 2;
            sub(')');
          } else if (src[i] === '`') {
            i++;
            sub('`');
          } else word += src[i++];
        }
        i++;
      } else if (c === '$' && src[i + 1] === '(') {
        i += 2;
        sub(')');
      } else if (c === '`') {
        i++;
        sub('`');
      } else if (c === '(') {
        endCmd();
        i++;
        scan(')');
      } else if (c === '#' && !has) {
        while (i < src.length && src[i] !== '\n') i++;
      } else if (c === '<' && src[i + 1] === '<' && src[i + 2] !== '<') {
        endWord();
        i += src[i + 2] === '-' ? 3 : 2;
        while (src[i] === ' ' || src[i] === '\t') i++;
        let d = '';
        while (i < src.length && !/[\s;&|()<>]/.test(src[i])) {
          if (!`'"\\`.includes(src[i])) d += src[i];
          i++;
        }
        docs.push(d);
      } else if (c === '\n') {
        endCmd();
        i++;
        for (const d of docs)
          while (i < src.length) {
            let e = src.indexOf('\n', i);
            if (e < 0) e = src.length;
            const line = src.slice(i, e).replace(/^\t+/, '');
            i = e + 1;
            if (line === d) break;
          }
        docs = [];
      } else if (c === ' ' || c === '\t') {
        endWord();
        i++;
      } else if (';&|)'.includes(c)) {
        endCmd();
        i++;
      } else {
        word += c;
        has = true;
        i++;
      }
    }
    endCmd();
  }
  scan('');
  return out;
}

const WRAPPERS = new Set(['sudo', 'env', 'command', 'builtin', 'exec', 'nohup', 'time', 'nice', 'timeout', 'stdbuf']);
for (const w of ['xargs', 'then', 'do', 'else', 'elif', 'if', 'while', 'until', '{', '!']) WRAPPERS.add(w);
// Krótkie opcje wrapperów z osobnym argumentem (sudo -u root git …).
const WRAP_ARG = { sudo: 'ugCDhprtU', env: 'uC', exec: 'a', time: 'fo', nice: 'n', timeout: 'sk', xargs: 'IdEaLnPs' };
const SHELLS = new Set(['sh', 'bash', 'zsh', 'dash']);
const DECLARE = new Set(['export', 'declare', 'typeset', 'local', 'readonly']);
const flag = (a, ...names) => a.some(x => names.includes(x));
const short = (a, letter) => a.some(x => /^-[A-Za-z]+$/.test(x) && x.includes(letter));
// --name albo jego skrót (git przyjmuje jednoznaczne skróty długich opcji) z co najmniej min znakami
const long = (x, name, min) => {
  const m = /^--([^=]+)/.exec(x);
  return !!m && m[1].length >= min && name.startsWith(m[1]);
};

// Opcje git commit: krótkie rozbite z grup (-aF → -a, -F), długie bez wartości; argumenty opcji pominięte.
function commitOpts(a) {
  const out = [];
  for (let k = 0; k < a.length; k++) {
    const x = a[k];
    if (x === '--') break;
    if (x.startsWith('--')) {
      out.push(x);
      if (/^--(message|file|author|date|template|reuse-message|reedit-message|fixup|squash|trailer|cleanup)$/.test(x)) k++;
    } else if (/^-[A-Za-z]/.test(x))
      for (let j = 1; j < x.length; j++) {
        out.push('-' + x[j]);
        if ('mFcCtSu'.includes(x[j])) {
          if (j === x.length - 1 && 'mFcCt'.includes(x[j])) k++;
          break;
        }
      }
  }
  return out;
}

function commitReason(a) {
  const o = commitOpts(a);
  if (o.some(x => x === '-n' || long(x, 'no-verify', 4)))
    return 'commit z pominięciem bramki (--no-verify) może zrobić tylko użytkownik';
  if (o.some(x => x === '-F' || x === '-t' || long(x, 'file', 3) || long(x, 'template', 2)))
    return 'commit z treścią albo szablonem z pliku (-F, --template) może wczytać plik spoza projektu';
  return '';
}

function gitReason(argv) {
  const cfg = [];
  let k = 0;
  for (; k < argv.length; k++) {
    const x = argv[k];
    if (x === '-c' || x === '--config-env') cfg.push(argv[++k] || '');
    else if (x.startsWith('--config-env=')) cfg.push(x.slice(13));
    else if (['-C', '--git-dir', '--work-tree', '--namespace'].includes(x)) k++;
    else if (!x.startsWith('-')) break;
  }
  const sub = argv[k],
    a = argv.slice(k + 1),
    opts = a.slice(0, a.includes('--') ? a.indexOf('--') : a.length);
  if (cfg.some(c => /^core\.hookspath/i.test(c)))
    return 'zmiana core.hooksPath w komendzie omija bramkę przed commitem';
  if (cfg.some(c => /^alias\./i.test(c))) return 'alias w komendzie omija listę blokad';
  if (cfg.some(c => /^include(if)?\./i.test(c))) return 'dołączanie konfiguracji w komendzie może wyłączyć bramkę';
  if (opts.some(x => long(x, 'pathspec-from-file', 10)))
    return '--pathspec-from-file może wczytać plik spoza projektu';
  switch (sub) {
    case 'push':
      return 'wysyłkę na serwer (git push) robi użytkownik';
    case 'reset':
      return flag(a, '--hard') ? 'git reset --hard kasuje niezapisane zmiany' : '';
    case 'clean':
      return (flag(a, '--force') || short(a, 'f')) && !(flag(a, '--dry-run') || short(a, 'n'))
        ? 'git clean -f kasuje pliki spoza gita'
        : '';
    case 'checkout': {
      // argumenty pozycyjne bez nazw gałęzi z -b/-B/--orphan; dwa i więcej to commit i pliki
      let pos = 0;
      for (let j = 0; j < opts.length; j++)
        if (['-b', '-B', '--orphan'].includes(opts[j])) j++;
        else if (!opts[j].startsWith('-')) pos++;
      return (a.includes('--') && a.indexOf('--') < a.length - 1) ||
        pos > 1 ||
        flag(a, '.', '--force') ||
        short(opts, 'f')
        ? 'git checkout z plikami albo z -f kasuje niezapisane zmiany'
        : '';
    }
    case 'restore':
      return (flag(a, '--staged') || short(a, 'S')) && !(flag(a, '--worktree') || short(a, 'W'))
        ? ''
        : 'git restore kasuje niezapisane zmiany w plikach';
    case 'rm':
      return flag(opts, '--force') || short(opts, 'f') ? 'git rm -f kasuje niezapisane zmiany' : '';
    case 'worktree':
      return a[0] === 'remove' && (flag(a, '--force') || short(a, 'f'))
        ? 'git worktree remove --force kasuje niezapisane zmiany'
        : '';
    case 'switch':
      return flag(a, '-f', '--force', '--discard-changes', '-C', '--force-create')
        ? 'git switch z wymuszeniem kasuje zmiany albo nadpisuje gałąź'
        : '';
    case 'branch':
      return short(a, 'D') || flag(a, '-f', '--force', '-M')
        ? 'wymuszone usuwanie albo nadpisywanie gałęzi gubi commity'
        : '';
    case 'stash':
      return ['drop', 'clear'].includes(a[0]) ? 'git stash drop/clear kasuje odłożone zmiany' : '';
    case 'commit':
      return commitReason(a);
    case 'rebase':
      return flag(a, '--abort', '--quit', '--continue', '--skip', '--show-current-patch', '--edit-todo')
        ? ''
        : 'git rebase przepisuje historię';
    case 'filter-branch':
    case 'filter-repo':
      return 'przepisywanie historii';
    case 'reflog':
      return ['expire', 'delete'].includes(a[0]) ? 'kasowanie reflogu usuwa możliwość odzyskania commitów' : '';
    case 'update-ref':
      return flag(a, '-d') ? 'usuwanie referencji gubi commity' : '';
    case 'gc':
      return a.some(x => /^--prune=(now|all)/.test(x)) ? 'natychmiastowe czyszczenie usuwa zgubione commity' : '';
    case 'config': {
      const i = a.findIndex(x => /^core\.hookspath$/i.test(x));
      const unset = a.some(x => /^(--)?(unset|unset-all)$/.test(x));
      if ((flag(a, '--remove-section', 'remove-section') && a.includes('core')) || (i >= 0 && unset))
        return 'wyłączenie bramki przed commitem';
      const al = a.findIndex(x => /^(alias|include|includeif)\./i.test(x));
      if (al >= 0 && a[al + 1] !== undefined) return 'alias albo dołączona konfiguracja omija listę blokad';
      return i >= 0 && a[i + 1] !== undefined && a[i + 1] !== '.githooks' ? 'wyłączenie bramki przed commitem' : '';
    }
  }
  return '';
}

// Przechodzi przez wszystkie komendy (także w sh -c, eval, find -exec) i woła visit(exe, argumenty, ustawiane zmienne).
function walk(src, depth, visit) {
  if (depth > 3) return;
  for (const argv of commands(src)) run(argv, depth, visit);
}

function run(argv, depth, visit) {
  if (depth > 3) return;
  const vars = [];
  let k = 0;
  while (k < argv.length) {
    const m = /^([A-Za-z_]\w*)=/.exec(argv[k]);
    if (m) {
      vars.push(m[1]);
      k++;
    } else if (WRAPPERS.has(argv[k])) {
      const w = argv[k++];
      while (k < argv.length && /^(-.*|\d+(\.\d+)?[smhd]?)$/.test(argv[k])) {
        const x = argv[k++];
        if (w === 'env' && /^(-S|--split-string)/.test(x))
          walk(x.replace(/^(-S|--split-string=?)/, '') || argv[k++] || '', depth + 1, visit);
        else if (/^-[A-Za-z]$/.test(x) && (WRAP_ARG[w] || '').includes(x[1])) k++;
      }
    } else break;
  }
  const exe = (argv[k] || '').split('/').pop(),
    rest = argv.slice(k + 1);
  if (DECLARE.has(exe)) for (const x of rest) if (/^[A-Za-z_]\w*(=|$)/.test(x)) vars.push(x.split('=')[0]);
  visit(exe, rest, vars);
  if (SHELLS.has(exe)) {
    const c = rest.findIndex(x => /^-[a-z]*c[a-z]*$/.test(x));
    if (c >= 0 && rest[c + 1] !== undefined) walk(rest[c + 1], depth + 1, visit);
  } else if (exe === 'eval') walk(rest.join(' '), depth + 1, visit);
  else if (exe === 'find')
    for (let j = 0; j < rest.length; j++)
      if (['-exec', '-execdir', '-ok', '-okdir'].includes(rest[j])) {
        const e = rest.findIndex((x, n) => n > j && (x === ';' || x === '+'));
        run(rest.slice(j + 1, e < 0 ? rest.length : e), depth + 1, visit);
        if (e > j) j = e;
      }
}

function check(src) {
  let reason = '',
    git = false,
    gitVars = false;
  walk(src, 0, (exe, rest, vars) => {
    if (vars.some(v => v.startsWith('GIT_'))) gitVars = true;
    if (exe === 'git') {
      git = true;
      reason = reason || gitReason(rest);
    }
  });
  if (reason) return reason;
  return git && gitVars ? 'zmienne GIT_* przed komendą mogą wyłączyć bramkę albo przekierować gita' : '';
}

let input = '';
process.stdin.on('data', d => (input += d));
process.stdin.on('end', () => {
  const own = path.join(process.env.CLAUDE_PROJECT_DIR || '', '.claude', 'hooks', 'blokada-gita.js');
  if (process.env.CLAUDE_PROJECT_DIR && fs.existsSync(own) && fs.realpathSync(own) !== fs.realpathSync(__filename))
    process.exit(0);
  let cmd = '';
  try {
    cmd = String(JSON.parse(input).tool_input.command || '');
  } catch (e) {
    process.exit(0);
  }
  const reason = check(cmd);
  if (reason)
    process.stdout.write(
      JSON.stringify({
        hookSpecificOutput: {
          hookEventName: 'PreToolUse',
          permissionDecision: 'deny',
          permissionDecisionReason: `Zablokowane przez .claude/hooks/blokada-gita.js: ${reason}. Nie obchodź blokady innym sposobem. Jeśli ta komenda jest potrzebna, wyjaśnij użytkownikowi po co i poproś o samodzielne wykonanie.`,
        },
      }) + '\n'
    );
  process.exit(0);
});
