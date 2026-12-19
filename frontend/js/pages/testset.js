// testset.js — the "Test Set" page (#/test):
// Draws random, leak-free comments from the 8 study subreddits to build a balanced isolated Test Set,
// with a live countdown per subreddit, Skip button, and keyboard shortcuts (1-4 label, S skip).

import { app, crumb, h, api, send, enc, md, fmtDate, onLeave, currentNav } from '../utils.js';
import { getLabels, getAnnotator } from '../store.js';
import { toggleChip } from '../components/toggleChip.js';
import { mediaBlock } from '../components/postCard.js';

const state = {
  target: 8,
  selectedSub: '',      // '' = auto (weighted random from subreddits with remaining > 0)
  warOnly: true,
  item: null,
  status: null,
  loading: false,
};

export async function viewTestSet() {
  const nav = currentNav();
  crumb.textContent = '/ Test Set';
  app.replaceChildren(h('div', { class: 'empty' }, 'Loading Test Set builder…'));

  const me = getAnnotator();
  let labels;
  try {
    labels = await getLabels(true);
  } catch (e) {
    if (nav === currentNav()) app.replaceChildren(h('div', { class: 'card empty error' }, e.message));
    return;
  }
  if (nav !== currentNav()) return;

  const statusBox = h('div', {});
  const cardBox = h('div', {});
  const recentBox = h('div', {});

  async function loadNext() {
    if (state.loading) return;
    state.loading = true;
    cardBox.replaceChildren(h('div', { class: 'card empty' }, 'Drawing random comment…'));
    try {
      const url = `/api/testset/next?sub=${enc(state.selectedSub)}&target=${enc(state.target)}&war_only=${state.warOnly ? '1' : '0'}`;
      const res = await api(url);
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
      const res = await send('POST', '/api/testset/label', {
        item: state.item,
        annotator: me,
        label_id: labelId,
        note: noteVal || '',
        target_per_sub: state.target,
      });
      if (nav !== currentNav()) return;
      state.status = res.status;
      // If we were focused on a single sub and just finished it, switch back to auto
      if (state.selectedSub) {
        const sObj = state.status.subreddits.find(s => s.subreddit === state.selectedSub);
        if (sObj && sObj.remaining === 0) state.selectedSub = '';
      }
      state.loading = false;
      await loadNext();
    } catch (e) {
      state.loading = false;
      alert(e.message);
    }
  }

  async function skipCurrent() {
    if (!state.item || state.loading) return;
    state.loading = true;
    try {
      const res = await send('POST', '/api/testset/skip', {
        comment_id: state.item.comment_id,
        target_per_sub: state.target,
      });
      if (nav !== currentNav()) return;
      state.status = res.status;
      state.loading = false;
      await loadNext();
    } catch (e) {
      state.loading = false;
      alert(e.message);
    }
  }

  async function undoLabel(commentId) {
    if (state.loading) return;
    try {
      const res = await send('DELETE', `/api/testset/label?comment_id=${enc(commentId)}&target=${enc(state.target)}`);
      if (nav !== currentNav()) return;
      state.status = res.status;
      paintStatus();
      paintRecent();
    } catch (e) {
      alert(e.message);
    }
  }

  function paintStatus() {
    const st = state.status;
    if (!st) return;

    const pct = st.total_target ? Math.min(100, Math.round(((st.total_target - st.total_remaining) / st.total_target) * 100)) : 100;

    const targetInput = h('input', {
      type: 'number',
      min: 1,
      max: 50,
      value: state.target,
      class: 'ts-target-input',
      onchange: (e) => {
        state.target = Math.max(1, Math.min(50, +e.target.value || 8));
        loadNext();
      },
    });

    const warChip = toggleChip('Russia–Ukraine topic filter', state.warOnly, (on) => {
      state.warOnly = on;
      loadNext();
    }, 'Only draw war-related threads on general subreddits (does not filter by propaganda class)');

    const autoBtn = h('button', {
      type: 'button',
      class: 'ts-sub-tile ts-auto-tile' + (state.selectedSub === '' ? ' active' : ''),
      onclick: () => { state.selectedSub = ''; loadNext(); },
    },
      h('div', { class: 'ts-sub-name' }, '🎲 Auto (random needed)'),
      h('div', { class: 'ts-sub-count ' + (st.total_remaining === 0 ? 'done' : 'rem') },
        st.total_remaining === 0 ? '✓ All targets reached!' : `${st.total_remaining} left total`),
      h('div', { class: 'small muted' }, `${st.total_combined} total (${st.total_existing} existing + ${st.total_added} new)`));

    const tiles = st.subreddits.map(s => {
      const isDone = s.remaining === 0;
      const isActive = state.selectedSub === s.subreddit;
      return h('button', {
        type: 'button',
        class: 'ts-sub-tile' + (isDone ? ' is-done' : '') + (isActive ? ' active' : ''),
        disabled: !s.indexed,
        title: s.indexed ? `Click to draw only from r/${s.subreddit}` : 'Not indexed locally',
        onclick: () => { state.selectedSub = s.subreddit; loadNext(); },
      },
        h('div', { class: 'ts-sub-name' }, 'r/' + s.subreddit),
        h('div', { class: 'ts-sub-count ' + (isDone ? 'done' : 'rem') },
          isDone ? `✓ Done (${s.done}/${s.target})` : `${s.remaining} left`),
        h('div', { class: 'small muted' }, `${s.existing} old + ${s.added} new`));
    });

    // Combined class counts
    const classChips = labels.map(l => {
      const cnt = st.by_label[l.name] || 0;
      return h('span', { class: 'chip ts-class-chip', style: `--label-color:${l.color}` },
        h('span', { class: 'label-dot' }), `${l.name.split('/')[0].trim()}: `, h('b', {}, String(cnt)));
    });

    statusBox.replaceChildren(
      h('div', { class: 'card section' },
        h('div', { class: 'ts-head' },
          h('div', {},
            h('h2', {}, 'Isolated Test Set Builder'),
            h('p', { class: 'small muted' },
              'Draws random comments excluded from Train, Val, Unlabelled, and prior annotations. ' +
              'New labels are saved to annotations/test_extra.jsonl.')),
          h('div', { class: 'ts-controls' },
            h('label', { class: 'small' }, 'Target / sub: ', targetInput),
            warChip)),
        h('div', { class: 'ts-progress-row' },
          h('div', { class: 'sq-bar ts-big-bar' }, h('span', { style: `width:${pct}%` })),
          h('span', { class: 'ts-big-countdown' },
            st.total_remaining === 0 ? '🎉 0 left — Test Set complete!' : `${st.total_remaining} left (${pct}%)`)),
        h('div', { class: 'ts-sub-grid' }, autoBtn, ...tiles),
        h('div', { class: 'chip-row ts-class-row' },
          h('span', { class: 'small muted' }, 'Combined Test classes:'),
          ...classChips,
          h('span', { class: 'small muted', style: 'margin-left:auto' }, `Skipped: ${st.skipped_count}`)))
    );
  }

  function threadView(it) {
    const ancestors = (it.context || []).map((c, idx) => h('div', { class: 'sq-ctx' },
      h('div', { class: 'small muted' },
        `${idx === 0 ? 'Top-level comment' : 'Reply'} · `,
        c.author ? h('b', {}, 'u/' + c.author) : h('i', {}, 'unavailable')),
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
          it.controversiality ? ' · ⚡ controversial' : ''),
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
      const done = state.status && state.status.total_remaining === 0 && !state.selectedSub;
      cardBox.replaceChildren(h('div', { class: 'card section empty' },
        done
          ? h('div', {},
              h('h3', {}, '✓ All 8 subreddits reached the target!'),
              h('p', { class: 'small muted' }, 'You can click any specific subreddit above if you want to add extra test comments, or raise the Target / sub.'))
          : h('div', {},
              h('p', {}, 'No eligible comment found for this filter. Try clicking another subreddit or turning off the topic filter.'),
              h('button', { class: 'btn primary', onclick: loadNext }, 'Try again'))));
      keyHandler.choose = null;
      keyHandler.skip = null;
      return;
    }

    const note = h('input', { type: 'text', class: 'sq-note', placeholder: 'Note (optional) — e.g. borderline sarcasm' });

    keyHandler.choose = (n) => { if (labels[n - 1]) chooseLabel(labels[n - 1].id, note.value); };
    keyHandler.skip = () => skipCurrent();

    cardBox.replaceChildren(
      h('div', { class: 'card section sq-item' },
        h('div', { class: 'chip-row sq-meta' },
          h('span', { class: 'chip' }, 'r/' + it.subreddit),
          h('span', { class: 'chip' }, fmtDate(it.created)),
          it.period ? h('span', { class: 'chip' }, it.period === 'before' ? 'before invasion' : 'after invasion') : null,
          h('span', { class: 'small muted' }, `id: ${it.comment_id}`),
          h('button', {
            type: 'button',
            class: 'btn ts-skip-btn',
            style: 'margin-left:auto',
            title: 'Skip only if off-topic / broken (shortcut: S)',
            onclick: skipCurrent,
          }, '⏭ Skip (S)')),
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
          h('button', { type: 'button', class: 'btn ts-skip-btn', onclick: skipCurrent }, '⏭ Skip comment')),
        h('div', { class: 'small muted', style: 'margin-top:8px' },
          'Keys: 1–4 label · S skip (use Skip only for off-topic or broken comments so the Test Set stays unbiased!)'))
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
        h('h3', {}, `Recently added to Test Set (${state.status.total_added})`),
        h('div', { class: 'ts-recent-list' },
          ...list.map(r => h('div', { class: 'ts-recent-row' },
            h('span', { class: 'chip' }, 'r/' + r.subreddit),
            h('b', { class: 'small' }, r.label),
            h('span', { class: 'small muted ts-recent-text' }, r.text + (r.text.length >= 140 ? '…' : '')),
            h('button', {
              type: 'button',
              class: 'btn',
              title: 'Remove from test_extra.jsonl',
              onclick: () => undoLabel(r.comment_id),
            }, '✕')))))
    );
  }

  function paintAll() {
    paintStatus();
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

  app.replaceChildren(statusBox, cardBox, recentBox);
  await loadNext();
}
