// trainset.js — the "Train (AL)" page (#/train):
// Persistent header counter (class targets + Subreddit x Class matrix) + 2 sub-tabs:
//   1. "Look in CSV"  (Training/to_check.csv — Active Learning queue, blind by default)
//   2. "Manual / Hunt" (keyword search + optional Smart Hunt Assist for rare classes)

import { app, crumb, h, api, send, enc, md, fmtDate, onLeave, currentNav } from '../utils.js';
import { getLabels, getAnnotator } from '../store.js';
import { toggleChip } from '../components/toggleChip.js';
import { mediaBlock } from '../components/postCard.js';

const SHORT_NAMES = {
  'Neutral / Non-propaganda': 'Neutral',
  'Name Calling / Ad Hominem': 'Name Calling',
  'Whataboutism / Distraction': 'Whataboutism',
  'Appeal to Fear / Catastrophizing': 'Appeal to Fear',
};

const state = {
  subtab: 'csv',        // 'csv' | 'hunt'
  targetRare: 25,
  showMatrix: true,

  // CSV sub-tab state
  csvMode: 'uncertain', // 'uncertain' | 'whataboutism' | 'fear' | 'all'
  csvSub: '',
  showHint: true,
  csvRemainingInFilter: 0,

  // Hunt sub-tab state
  huntSubs: null,       // Set of active subreddits (null = all 8)
  huntAssist: true,
  huntPreset: 'fear',   // 'fear' | 'whataboutism' | 'name_calling'
  huntQuery: '',
  warOnly: true,

  item: null,
  returnStack: [],      // when picking a parent comment, remember the thread we came from
  labelledIds: new Set(),
  status: null,
  loading: false,
};

export async function viewTrainSet() {
  const nav = currentNav();
  crumb.textContent = '/ Train (AL)';
  app.replaceChildren(h('div', { class: 'empty' }, 'Loading Train / Active Learning studio…'));

  const me = getAnnotator();
  let labels;
  try {
    labels = await getLabels(true);
  } catch (e) {
    if (nav === currentNav()) app.replaceChildren(h('div', { class: 'card empty error' }, e.message));
    return;
  }
  if (nav !== currentNav()) return;

  const headerBox = h('div', {});
  const tabsBox = h('div', {});
  const cardBox = h('div', {});
  const recentBox = h('div', {});

  async function loadNext() {
    if (state.loading) return;
    state.loading = true;
    state.returnStack = [];
    cardBox.replaceChildren(h('div', { class: 'card empty' },
      state.subtab === 'csv' ? 'Loading next comment from to_check.csv…' : 'Searching archives for matching comment…'));
    try {
      let res;
      if (state.subtab === 'csv') {
        const url = `/api/trainset/csv_next?mode=${enc(state.csvMode)}&sub=${enc(state.csvSub)}&target_rare=${enc(state.targetRare)}`;
        res = await api(url);
        state.csvRemainingInFilter = res.remaining_in_filter || 0;
      } else {
        const preset = state.huntAssist ? state.huntPreset : '';
        const q = state.huntAssist ? '' : state.huntQuery;
        const subParam = state.huntSubs ? [...state.huntSubs].join(',') : '';
        const url = `/api/trainset/hunt?q=${enc(q)}&preset=${enc(preset)}&sub=${enc(subParam)}&war_only=${state.warOnly ? '1' : '0'}&target_rare=${enc(state.targetRare)}`;
        res = await api(url);
      }
      if (nav !== currentNav()) return;
      state.status = res.status;
      state.item = res.item;
      paintAll();
    } catch (e) {
      if (nav === currentNav()) cardBox.replaceChildren(h('div', { class: 'card empty error' }, e.message));
    } finally {
      state.loading = false;
    }
  }

  async function chooseLabel(labelId, noteVal) {
    if (!state.item || state.loading) return;
    if (!me) {
      alert('Set your annotator name first on the Labels page.');
      return;
    }
    state.loading = true;
    try {
      const res = await send('POST', '/api/trainset/label', {
        item: state.item,
        annotator: me,
        label_id: labelId,
        note: noteVal || '',
        target_rare: state.targetRare,
      });
      if (nav !== currentNav()) return;
      state.status = res.status;
      state.labelledIds.add(state.item.comment_id);
      state.loading = false;
      if (state.returnStack.length) {
        state.item = state.returnStack.pop();
        paintAll();
      } else {
        await loadNext();
      }
    } catch (e) {
      state.loading = false;
      alert(e.message);
    }
  }

  async function skipCurrent() {
    if (!state.item || state.loading) return;
    state.loading = true;
    try {
      const res = await send('POST', '/api/trainset/skip', {
        comment_id: state.item.comment_id,
        target_rare: state.targetRare,
      });
      if (nav !== currentNav()) return;
      state.status = res.status;
      state.loading = false;
      if (state.returnStack.length) {
        state.item = state.returnStack.pop();
        paintAll();
      } else {
        await loadNext();
      }
    } catch (e) {
      state.loading = false;
      alert(e.message);
    }
  }

  async function pickParent(sub, cid) {
    if (state.loading) return;
    state.loading = true;
    try {
      const res = await api(`/api/trainset/pick?sub=${enc(sub)}&comment_id=${enc(cid)}&target_rare=${enc(state.targetRare)}`);
      if (nav !== currentNav()) return;
      if (state.item) state.returnStack.push(state.item);
      state.status = res.status;
      state.item = res.item;
      paintAll();
    } catch (e) {
      alert(e.message);
    } finally {
      state.loading = false;
    }
  }

  function backToThread() {
    if (!state.returnStack.length || state.loading) return;
    state.item = state.returnStack.pop();
    paintAll();
  }

  async function undoLabel(commentId) {
    if (state.loading) return;
    try {
      const res = await send('DELETE', `/api/trainset/label?comment_id=${enc(commentId)}&target_rare=${enc(state.targetRare)}`);
      if (nav !== currentNav()) return;
      state.status = res.status;
      paintHeader();
      paintRecent();
    } catch (e) {
      alert(e.message);
    }
  }

  /* ============================================================ Header Counter */

  function paintHeader() {
    const st = state.status;
    if (!st) return;

    const colorOf = name => (labels.find(l => l.name === name)?.color) || '#64748b';

    const targetInput = h('input', {
      type: 'number',
      min: 5,
      max: 150,
      value: state.targetRare,
      class: 'ts-target-input',
      onchange: (e) => {
        state.targetRare = Math.max(5, Math.min(150, +e.target.value || 25));
        loadNext();
      },
    });

    const classCards = st.classes.map(c => {
      const pct = c.target ? Math.min(100, Math.round((c.done / c.target) * 100)) : 100;
      const isDone = c.remaining === 0;
      return h('div', { class: 'tr-cls-card' + (isDone ? ' is-done' : ''), style: `--label-color:${colorOf(c.name)}` },
        h('div', { class: 'tr-cls-top' },
          h('span', { class: 'label-dot' }),
          h('b', { class: 'tr-cls-name' }, SHORT_NAMES[c.name] || c.name)),
        h('div', { class: 'tr-cls-num ' + (isDone ? 'done' : 'rem') },
          isDone ? `✓ ${c.done} / ${c.target}` : `${c.remaining} left (${c.done}/${c.target})`),
        h('div', { class: 'sq-bar tr-cls-bar' }, h('span', { style: `width:${pct}%; background:${colorOf(c.name)}` })),
        h('div', { class: 'small muted' }, `${c.existing} old + ${c.added} new`));
    });

    const matrixToggle = h('button', {
      type: 'button',
      class: 'btn',
      onclick: () => { state.showMatrix = !state.showMatrix; paintHeader(); },
    }, state.showMatrix ? '▾ Hide subreddit breakdown' : '▸ Show subreddit breakdown');

    const perSubTarget = {};
    for (const c of st.classes) {
      perSubTarget[c.name] = Math.max(1, Math.ceil(c.target / st.subreddits.length));
    }

    const cell = (val, tgt) => {
      const done = val >= tgt;
      const cls = done ? 'tr-done-cell' : (val === 0 ? 'tr-zero' : 'tr-partial');
      return h('td', { class: cls }, done ? `✓ ${val}/${tgt}` : `${val}/${tgt}`);
    };

    const matrixTable = state.showMatrix ? h('table', { class: 'tr-matrix' },
      h('thead', {},
        h('tr', {},
          h('th', {}, 'Subreddit (click to filter)'),
          h('th', {}, `Neutral (/${perSubTarget['Neutral / Non-propaganda']})`),
          h('th', {}, `Name Calling (/${perSubTarget['Name Calling / Ad Hominem']})`),
          h('th', {}, `Whataboutism (/${perSubTarget['Whataboutism / Distraction']})`),
          h('th', {}, `Appeal to Fear (/${perSubTarget['Appeal to Fear / Catastrophizing']})`),
          h('th', {}, 'Total'))),
      h('tbody', {},
        ...st.subreddits.map(s => {
          const cnt = s.counts;
          const allSubs = st.subreddits.map(x => x.subreddit);
          const activeSet = state.huntSubs || new Set(allSubs);
          const activeSub = state.subtab === 'csv'
            ? (state.csvSub === s.subreddit)
            : (state.huntSubs != null && activeSet.has(s.subreddit));
          return h('tr', {
            class: 'tr-matrix-row' + (activeSub ? ' active' : ''),
            title: state.subtab === 'csv'
              ? `Click to filter CSV to r/${s.subreddit}`
              : `Click to toggle r/${s.subreddit} ON/OFF in Hunt`,
            onclick: () => {
              if (state.subtab === 'csv') {
                state.csvSub = (state.csvSub === s.subreddit ? '' : s.subreddit);
              } else {
                const next = new Set(state.huntSubs || allSubs);
                if (next.has(s.subreddit)) {
                  if (next.size > 1) next.delete(s.subreddit);
                } else {
                  next.add(s.subreddit);
                }
                state.huntSubs = (next.size === allSubs.length) ? null : next;
              }
              loadNext();
            },
          },
            h('td', {}, h('b', {}, 'r/' + s.subreddit)),
            cell(cnt['Neutral / Non-propaganda'] || 0, perSubTarget['Neutral / Non-propaganda']),
            cell(cnt['Name Calling / Ad Hominem'] || 0, perSubTarget['Name Calling / Ad Hominem']),
            cell(cnt['Whataboutism / Distraction'] || 0, perSubTarget['Whataboutism / Distraction']),
            cell(cnt['Appeal to Fear / Catastrophizing'] || 0, perSubTarget['Appeal to Fear / Catastrophizing']),
            h('td', {}, h('b', {}, String(s.total))));
        }))) : null;

    headerBox.replaceChildren(
      h('div', { class: 'card section' },
        h('div', { class: 'ts-head' },
          h('div', {},
            h('h2', {}, 'Train Set Builder — Active Learning & Rare-Class Hunt'),
            h('p', { class: 'small muted' },
              `Combined Train: ${st.total_combined} (${st.total_existing} existing + ${st.total_added} new) · ` +
              'Protected: excludes Test Set & Val Set automatically · Saves to annotations/train_extra.jsonl')),
          h('div', { class: 'ts-controls' },
            h('label', { class: 'small' }, 'Rare-class target: ', targetInput),
            matrixToggle)),
        h('div', { class: 'tr-cls-grid' }, ...classCards),
        matrixTable)
    );
  }

  /* ============================================================ Sub-tabs & Controls */

  function subSelect(value, onChange) {
    const subs = (state.status?.subreddits || []).map(s => s.subreddit);
    const sel = h('select', { class: 'tr-select', onchange: (e) => onChange(e.target.value) },
      h('option', { value: '' }, 'All 8 subreddits'),
      ...subs.map(s => h('option', { value: s, selected: value === s ? 'selected' : null }, 'r/' + s)));
    sel.value = value;
    return sel;
  }

  function paintTabs() {
    const cs = state.status?.csv_stats || {};

    const tabBar = h('div', { class: 'sq-tabs tr-subtabs' },
      h('button', {
        type: 'button',
        class: 'sq-tab' + (state.subtab === 'csv' ? ' active' : ''),
        onclick: () => { if (state.subtab !== 'csv') { state.subtab = 'csv'; loadNext(); } },
      }, `📄 Look in CSV (${cs.uncertain ?? 0} uncertain)`),
      h('button', {
        type: 'button',
        class: 'sq-tab' + (state.subtab === 'hunt' ? ' active' : ''),
        onclick: () => { if (state.subtab !== 'hunt') { state.subtab = 'hunt'; loadNext(); } },
      }, '🔍 Manual Search / Hunt'));

    let controls;
    if (state.subtab === 'csv') {
      const modes = [
        ['uncertain', `Uncertain <80% (${cs.uncertain ?? 0})`],
        ['whataboutism', `Suspect Whataboutism (${cs.suspect_what ?? 0})`],
        ['fear', `Suspect Appeal to Fear (${cs.suspect_fear ?? 0})`],
        ['all', `All remaining (${cs.remaining ?? 0})`],
      ];
      const hintChip = toggleChip('Show model hint', state.showHint, (on) => {
        state.showHint = on;
        paintCard();
      }, 'Off by default so you label blind without anchoring bias');

      controls = h('div', { class: 'chip-row tr-ctrl-row' },
        ...modes.map(([m, lbl]) => h('button', {
          type: 'button',
          class: 'btn' + (state.csvMode === m ? ' primary' : ''),
          onclick: () => { state.csvMode = m; loadNext(); },
        }, lbl)),
        subSelect(state.csvSub, (v) => { state.csvSub = v; loadNext(); }),
        hintChip);
    } else {
      const assistChip = toggleChip('✨ Smart Hunt Assist', state.huntAssist, (on) => {
        state.huntAssist = on;
        paintTabs();
        loadNext();
      }, 'Automatically search using curated keyword patterns for the chosen propaganda class');

      const warChip = toggleChip('War topic filter', state.warOnly, (on) => {
        state.warOnly = on;
        loadNext();
      });

      const presets = [
        ['fear', '🔥 Hunt Appeal to Fear'],
        ['whataboutism', '🎯 Hunt Whataboutism'],
        ['name_calling', '💢 Hunt Name Calling'],
      ];

      const queryInput = h('input', {
        type: 'text',
        class: 'tr-query-input',
        placeholder: 'Keywords (comma-separated, e.g. what about, iraq, nuclear, ww3)…',
        value: state.huntQuery,
        oninput: (e) => { state.huntQuery = e.target.value; },
        onkeydown: (e) => { if (e.key === 'Enter') loadNext(); },
      });

      const allSubs = (state.status?.subreddits || []).map(s => s.subreddit);
      const activeSet = state.huntSubs || new Set(allSubs);

      const subChips = allSubs.map(s => toggleChip('r/' + s, activeSet.has(s), (on) => {
        const next = new Set(state.huntSubs || allSubs);
        if (on) next.add(s);
        else if (next.size > 1) next.delete(s);
        state.huntSubs = (next.size === allSubs.length) ? null : next;
        paintAll();
        loadNext();
      }));

      const selectAllBtn = h('button', {
        type: 'button',
        class: 'btn',
        style: 'padding:3px 8px;font-size:12px',
        onclick: () => { state.huntSubs = null; loadNext(); },
      }, 'All 8');

      controls = h('div', { class: 'tr-hunt-controls' },
        h('div', { class: 'chip-row tr-ctrl-row' },
          assistChip,
          warChip,
          selectAllBtn),
        h('div', { class: 'chip-row tr-ctrl-row' },
          h('span', { class: 'small muted' }, 'Subreddits:'),
          ...subChips),
        state.huntAssist
          ? h('div', { class: 'chip-row tr-ctrl-row' },
              h('span', { class: 'small muted' }, 'Target class:'),
              ...presets.map(([p, lbl]) => h('button', {
                type: 'button',
                class: 'btn' + (state.huntPreset === p ? ' primary' : ''),
                onclick: () => { state.huntPreset = p; loadNext(); },
              }, lbl)),
              h('button', { type: 'button', class: 'btn', onclick: loadNext }, '🎲 Draw another'))
          : h('div', { class: 'chip-row tr-ctrl-row' },
              queryInput,
              h('button', { type: 'button', class: 'btn primary', onclick: loadNext }, '🔍 Search / Draw')));
    }

    tabsBox.replaceChildren(h('div', { class: 'card section' }, tabBar, controls));
  }

  /* ============================================================ Comment Card */

  function threadView(it) {
    const ancestors = (it.context || []).map((c, idx) => h('div', { class: 'sq-ctx' },
      h('div', { class: 'small muted', style: 'display:flex;align-items:center;gap:8px;flex-wrap:wrap' },
        h('span', {},
          `${idx === 0 ? 'Top-level comment' : 'Reply'} · `,
          c.author ? h('b', {}, 'u/' + c.author) : h('i', {}, 'unavailable')),
        c.id && c.text != null ? (
          state.labelledIds.has(c.id)
            ? h('span', { class: 'small', style: 'margin-left:auto;color:#16a34a;font-weight:700' }, '✓ Labelled')
            : h('button', {
                type: 'button',
                class: 'btn',
                style: 'margin-left:auto;padding:2px 8px;font-size:11.5px',
                title: 'Switch to label this parent comment instead (returns to this thread after)',
                onclick: () => pickParent(it.subreddit, c.id),
              }, '🎯 Label this instead')
        ) : null),
      c.text != null
        ? h('div', { class: 'md', html: md(c.text) })
        : h('div', { class: 'small muted' }, h('i', {}, '[parent comment not in archive]'))));

    return h('div', { class: 'sq-thread' },
      h('div', { class: 'sq-post' },
        h('div', { class: 'small muted' }, 'Post · r/' + it.subreddit),
        h('div', { class: 'sq-ptitle' }, it.post_title || '(untitled)'),
        it.post_text ? h('div', { class: 'md sq-ptext', html: md(it.post_text) }) : null,
        it.post_media ? mediaBlock(it.post_media) : null),
      ...ancestors,
      h('div', { class: 'sq-target' },
        h('div', { class: 'small' },
          h('b', {}, 'Comment to label'), ' · u/' + (it.author || '?'),
          ` · score ${it.score ?? 0}`,
          it.controversiality ? ' · ⚡ controversial' : '',
          it.matched_term ? h('span', { class: 'tr-match-badge' }, `matched: "${it.matched_term}"`) : null),
        h('div', { class: 'md sq-body', html: md(it.text) })));
  }

  const keyHandler = {};

  function paintCard() {
    if (!me) {
      cardBox.replaceChildren(h('div', { class: 'card notice' },
        'Set your annotator name first on the ', h('a', { href: '#/labels' }, 'Labels page'), '.'));
      return;
    }

    const it = state.item;
    if (!it) {
      cardBox.replaceChildren(h('div', { class: 'card section empty' },
        h('p', {}, state.subtab === 'csv'
          ? 'No more comments left in this CSV filter! Try switching to another filter or to Manual Search / Hunt.'
          : 'No matching comment found in this quick random scan. Click Draw again or try different keywords / All subreddits.'),
        h('button', { type: 'button', class: 'btn primary', onclick: loadNext }, 'Try again')));
      keyHandler.choose = null;
      keyHandler.skip = null;
      return;
    }

    const note = h('input', { type: 'text', class: 'sq-note', placeholder: 'Note (optional)' });
    keyHandler.choose = (n) => { if (labels[n - 1]) chooseLabel(labels[n - 1].id, note.value); };
    keyHandler.skip = () => skipCurrent();

    let hintBox = null;
    if (state.subtab === 'csv' && state.showHint && it.model_hint) {
      const mh = it.model_hint;
      const colorForShort = (shortName) => {
        const match = labels.find(l => l.name.startsWith(shortName));
        return match ? match.color : '#64748b';
      };
      const probItems = Object.entries(mh.probs || {})
        .sort((a, b) => b[1] - a[1])
        .map(([k, v]) => {
          const pct = (v * 100).toFixed(1);
          const col = colorForShort(k);
          return h('div', { class: 'tr-prob-item' },
            h('div', { class: 'tr-prob-head' },
              h('span', { class: 'label-dot', style: `background:${col}` }),
              h('span', {}, k),
              h('b', { style: 'margin-left:auto' }, `${pct}%`)),
            h('div', { class: 'sq-bar tr-prob-bar' },
              h('span', { style: `width:${pct}%; background:${col}` })));
        });
      hintBox = h('div', { class: 'tr-hint-box' },
        h('div', { class: 'tr-hint-title small' },
          h('b', {}, `🤖 Model guess: ${mh.pred}`),
          ` · confidence: ${(mh.confidence * 100).toFixed(1)}% · margin: ${(mh.margin * 100).toFixed(1)}%`),
        h('div', { class: 'tr-prob-grid' }, ...probItems));
    }

    cardBox.replaceChildren(
      h('div', { class: 'card section sq-item' },
        h('div', { class: 'chip-row sq-meta' },
          h('span', { class: 'chip' }, 'r/' + it.subreddit),
          it.created ? h('span', { class: 'chip' }, fmtDate(it.created)) : null,
          it.period ? h('span', { class: 'chip' }, it.period === 'before' ? 'before invasion' : 'after invasion') : null,
          h('span', { class: 'chip' }, state.subtab === 'csv'
            ? `CSV Queue (${state.csvRemainingInFilter} left)`
            : (state.huntAssist ? `Assist: ${state.huntPreset}` : 'Manual search')),
          h('span', { class: 'small muted' }, `id: ${it.comment_id}`),
          state.returnStack.length ? h('button', {
            type: 'button',
            class: 'btn primary',
            style: 'margin-left:auto',
            onclick: backToThread,
          }, '↩ Back to thread') : null,
          h('button', {
            type: 'button',
            class: 'btn ts-skip-btn',
            style: state.returnStack.length ? '' : 'margin-left:auto',
            onclick: skipCurrent,
          }, '⏭ Skip (S)')),
        hintBox,
        threadView(it),
        h('div', { class: 'sq-labels' },
          ...labels.map((l, i) => h('button', {
            type: 'button',
            class: 'sq-label',
            style: `--label-color:${l.color}`,
            title: l.description || '',
            onclick: () => chooseLabel(l.id, note.value),
          },
            h('span', { class: 'label-dot' }),
            h('span', { class: 'sq-lname' }, l.name),
            i < 9 ? h('kbd', { class: 'rm-key' }, String(i + 1)) : null))),
        h('div', { class: 'chip-row' },
          note,
          h('button', { type: 'button', class: 'btn ts-skip-btn', onclick: skipCurrent }, '⏭ Skip')),
        h('div', { class: 'small muted', style: 'margin-top:8px' },
          'Keys: 1–4 label · S skip (saves to annotations/train_extra.jsonl)'))
    );
  }

  function paintRecent() {
    const list = state.status?.recent || [];
    if (!list.length) {
      recentBox.replaceChildren();
      return;
    }
    recentBox.replaceChildren(
      h('div', { class: 'card section' },
        h('h3', {}, `Recently added to Train Set (${state.status.total_added})`),
        h('div', { class: 'ts-recent-list' },
          ...list.map(r => h('div', { class: 'ts-recent-row' },
            h('span', { class: 'chip' }, 'r/' + r.subreddit),
            h('b', { class: 'small' }, SHORT_NAMES[r.label] || r.label),
            h('span', { class: 'chip small muted' }, r.source),
            h('span', { class: 'small muted ts-recent-text' }, r.text + (r.text.length >= 140 ? '…' : '')),
            h('button', {
              type: 'button',
              class: 'btn',
              title: 'Remove from train_extra.jsonl',
              onclick: () => undoLabel(r.comment_id),
            }, '✕')))))
    );
  }

  function paintAll() {
    paintHeader();
    paintTabs();
    paintCard();
    paintRecent();
  }

  const onKey = (e) => {
    if (e.target?.closest?.('input, textarea, select') || e.ctrlKey || e.metaKey || e.altKey) return;
    if (/^[1-9]$/.test(e.key)) { e.preventDefault(); keyHandler.choose?.(+e.key); }
    else if (e.key === 's' || e.key === 'S') { e.preventDefault(); keyHandler.skip?.(); }
  };
  document.addEventListener('keydown', onKey);
  onLeave(() => document.removeEventListener('keydown', onKey));

  app.replaceChildren(headerBox, tabsBox, cardBox, recentBox);
  await loadNext();
}
