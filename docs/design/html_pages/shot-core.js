/* ============================================================
   乐图 · 截图界面原型 共享交互内核
   三套方案共用同一 DOM 结构，仅样式不同
   ============================================================ */
(function () {
  const stage = document.getElementById('stage');
  const sel   = document.getElementById('sel');
  const dims  = document.getElementById('dims');
  const bar   = document.getElementById('bar');
  const hint  = document.getElementById('hint');
  const toast = document.getElementById('toast');

  let S = { x: 0, y: 0, w: 0, h: 0 };
  let drag = null;
  let hasSel = true;
  const PLAN = document.body.dataset.plan || '1';

  const W = () => stage.clientWidth;
  const H = () => stage.clientHeight;

  function pos(e) {
    const r = stage.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(e.clientX - r.left, r.width)),
      y: Math.max(0, Math.min(e.clientY - r.top, r.height))
    };
  }
  const clampNum = (v, a, b) => Math.max(a, Math.min(v, b));

  function clampState() {
    S.w = clampNum(S.w, 24, W());
    S.h = clampNum(S.h, 24, H());
    S.x = clampNum(S.x, 0, W() - S.w);
    S.y = clampNum(S.y, 0, H() - S.h);
  }

  /* ---------------- 渲染 ---------------- */
  function layout() {
    if (!hasSel) {
      sel.style.display = 'none';
      dims.style.display = 'none';
      bar.style.display = 'none';
      if (hint) hint.classList.add('on');
      return;
    }
    sel.style.display = '';
    dims.style.display = '';
    bar.style.display = '';

    sel.style.left = S.x + 'px';
    sel.style.top = S.y + 'px';
    sel.style.width = S.w + 'px';
    sel.style.height = S.h + 'px';

    /* 尺寸标签：默认贴在选区上沿外侧，空间不足时移到内侧 */
    const labelTop = S.y > 30 ? S.y - 26 : S.y + 8;
    dims.style.left = clampNum(S.x + S.w / 2, 46, W() - 46) + 'px';
    dims.style.top = labelTop + 'px';
    dims.textContent = Math.round(S.w) + ' × ' + Math.round(S.h);

    /* 工具条：优先选区下方，空间不足移到上方 */
    const bw = bar.offsetWidth;
    const bh = bar.offsetHeight;
    let top = S.y + S.h + 14;
    if (top + bh > H() - 8) top = S.y - bh - 14;
    if (top < 8) top = clampNum(S.y + S.h - bh - 14, 8, H() - bh - 8);

    /* 方案 3：贴选区右下角，而不是居中 */
    if (PLAN === '3') {
      bar.style.left = clampNum(S.x + S.w - bw, 8, Math.max(8, W() - bw - 8)) + 'px';
    } else {
      bar.style.left = clampNum(S.x + S.w / 2 - bw / 2, 8, Math.max(8, W() - bw - 8)) + 'px';
    }
    bar.style.top = top + 'px';
  }

  function setState(n) {
    S = Object.assign({}, S, n);
    clampState();
    layout();
  }

  /* ---------------- 指针交互 ---------------- */
  stage.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    if (e.target.closest('.bar')) return;

    const hd = e.target.closest('.hd');
    if (hd) {
      drag = { mode: 'resize', dir: hd.dataset.dir, sx: e.clientX, sy: e.clientY, base: { ...S } };
      e.preventDefault();
      return;
    }
    if (e.target.closest('#sel')) {
      drag = { mode: 'move', sx: e.clientX, sy: e.clientY, base: { ...S } };
      e.preventDefault();
      return;
    }

    /* 空白处：新建选区 */
    const p = pos(e);
    hasSel = true;
    if (hint) hint.classList.remove('on');
    drag = { mode: 'create', ox: p.x, oy: p.y };
    S = { x: p.x, y: p.y, w: 24, h: 24 };
    layout();
    e.preventDefault();
  });

  window.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.sx;
    const dy = e.clientY - drag.sy;

    if (drag.mode === 'create') {
      const p = pos(e);
      const x = Math.min(drag.ox, p.x);
      const y = Math.min(drag.oy, p.y);
      setState({
        x, y,
        w: Math.max(4, Math.abs(p.x - drag.ox)),
        h: Math.max(4, Math.abs(p.y - drag.oy))
      });
    } else if (drag.mode === 'move') {
      setState({ x: drag.base.x + dx, y: drag.base.y + dy });
    } else if (drag.mode === 'resize') {
      const b = drag.base, d = drag.dir;
      let x = b.x, y = b.y, w = b.w, h = b.h;
      if (d.includes('e')) w = b.w + dx;
      if (d.includes('s')) h = b.h + dy;
      if (d.includes('w')) { x = b.x + dx; w = b.w - dx; }
      if (d.includes('n')) { y = b.y + dy; h = b.h - dy; }
      if (w < 24) { w = 24; if (d.includes('w')) x = b.x + b.w - 24; }
      if (h < 24) { h = 24; if (d.includes('n')) y = b.y + b.h - 24; }
      setState({ x, y, w, h });
    }
  });

  window.addEventListener('pointerup', () => {
    if (drag && drag.mode === 'create' && (S.w < 24 || S.h < 24)) {
      /* 只是点了一下，恢复默认选区 */
      initSel();
    }
    drag = null;
  });

  /* ---------------- 工具栏 ---------------- */
  document.querySelectorAll('.bar .tb').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const act = btn.dataset.act;
      if (act === 'expand') {
        bar.classList.toggle('expanded');
        setTimeout(layout, 0);
        return;
      }
      if (act === 'close') {
        hasSel = false; layout(); return;
      }
      if (act === 'ok' || act === 'copy' || act === 'save') {
        showToast(act === 'save' ? '已保存到 D:\\Pictures\\Screenshots' : '已复制到剪贴板');
        return;
      }
      btn.classList.toggle('on');
      btn.classList.toggle('active');
    });
  });

  let tt;
  function showToast(msg) {
    if (!toast) return;
    toast.textContent = msg;
    toast.classList.add('on');
    clearTimeout(tt);
    tt = setTimeout(() => toast.classList.remove('on'), 1600);
  }

  /* ---------------- 初始化 ---------------- */
  function initSel() {
    hasSel = true;
    if (hint) hint.classList.remove('on');
    const w = Math.min(W() * 0.44, 520);
    const h = Math.min(H() * 0.5, 330);
    S = { x: Math.round((W() - w) / 2), y: Math.round((H() - h) / 2 - 10), w: Math.round(w), h: Math.round(h) };
    layout();
  }

  window.addEventListener('resize', () => { clampState(); layout(); });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { hasSel = false; layout(); }
  });

  /* 重置按钮（演示用） */
  const resetBtn = document.getElementById('resetSel');
  if (resetBtn) resetBtn.addEventListener('click', initSel);

  /* 等字体与图片就位再量尺寸 */
  requestAnimationFrame(() => requestAnimationFrame(() => { initSel(); }));
})();
