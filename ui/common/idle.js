/* ============================================================================
   乐图 3.0 · 闲置隐藏控制器（arch §2.5 / R5）
   五条件用计数器实现，禁止用布尔互相覆盖：
     1) 指针静止（由调用方 bump 驱动）
     2) 无浮层打开      -> layers
     3) 无进行中动画/加载 -> busy
     4) 控件未被聚焦     -> focusInside
     5) 指针不在热区     -> pointerHot
   任一条件被打破 -> 立即淡入并重置计时器。
   prefers-reduced-motion 时不隐藏，改为 40% 半透明常显。
   ========================================================================== */
(function () {
  'use strict';

  var REDUCED = window.matchMedia
    ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
    : false;

  function IdleController(options) {
    var opts = options || {};
    this.target = opts.target;
    this.className = opts.className || 'ui';
    this.dimClass = opts.dimClass || 'dim';
    this.idleMs = typeof opts.idleMs === 'number' ? opts.idleMs : 2600;
    this.enabled = opts.enabled !== false;
    this.layers = 0;
    this.busy = 0;
    this.focusInside = false;
    this.pointerHot = false;
    this.pointerInside = true;
    this.visible = true;
    this._timer = null;
    this._reduced = REDUCED;
    this.show();
    this._schedule();
  }

  IdleController.prototype._canHide = function () {
    return this.enabled &&
      this.layers === 0 &&
      this.busy === 0 &&
      !this.focusInside &&
      !this.pointerHot &&
      this.pointerInside;
  };

  IdleController.prototype._schedule = function () {
    var self = this;
    if (this._timer) {
      clearTimeout(this._timer);
      this._timer = null;
    }
    if (!this.enabled || this._reduced) {
      return;
    }
    this._timer = setTimeout(function () {
      self._timer = null;
      if (self._canHide()) {
        self.hide();
      } else {
        self._schedule();
      }
    }, this.idleMs);
  };

  IdleController.prototype.show = function () {
    this.visible = true;
    if (this.target) {
      this.target.classList.add(this.className);
      this.target.classList.remove(this.dimClass);
    }
  };

  IdleController.prototype.hide = function () {
    if (this._reduced) {
      // 降低动效：不隐藏，只降到 40%
      if (this.target) {
        this.target.classList.add(this.dimClass);
      }
      return;
    }
    this.visible = false;
    if (this.target) {
      this.target.classList.remove(this.className);
    }
  };

  /** 任何用户活动：立即显示并重置计时器。 */
  IdleController.prototype.bump = function () {
    this.show();
    this._schedule();
  };

  IdleController.prototype.addLayer = function () {
    this.layers += 1;
    this.bump();
  };

  IdleController.prototype.removeLayer = function () {
    this.layers = Math.max(0, this.layers - 1);
    this._schedule();
  };

  IdleController.prototype.beginBusy = function () {
    this.busy += 1;
    this.bump();
  };

  IdleController.prototype.endBusy = function () {
    this.busy = Math.max(0, this.busy - 1);
    this._schedule();
  };

  IdleController.prototype.setFocusInside = function (value) {
    this.focusInside = !!value;
    if (this.focusInside) {
      this.bump();
    } else {
      this._schedule();
    }
  };

  IdleController.prototype.setPointerHot = function (value) {
    this.pointerHot = !!value;
    if (this.pointerHot) {
      this.bump();
    } else {
      this._schedule();
    }
  };

  IdleController.prototype.setPointerInside = function (value) {
    this.pointerInside = !!value;
    if (this.pointerInside) {
      this.bump();
    } else {
      // 指针已离开窗口：没有后续 bump 会重置计时器，直接停掉避免空转。
      if (this._timer) {
        clearTimeout(this._timer);
        this._timer = null;
      }
    }
  };

  IdleController.prototype.setEnabled = function (value) {
    this.enabled = !!value;
    if (!this.enabled) {
      if (this._timer) {
        clearTimeout(this._timer);
        this._timer = null;
      }
      this.show();
      return;
    }
    this.bump();
  };

  IdleController.prototype.destroy = function () {
    if (this._timer) {
      clearTimeout(this._timer);
      this._timer = null;
    }
  };

  var Letu = (window.Letu = window.Letu || {});
  Letu.IdleController = IdleController;
  Letu.prefersReducedMotion = REDUCED;
})();
