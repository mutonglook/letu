/* ============================================================================
   乐图 3.0 · JS <-> Python 桥（arch §3.0）
   暴露：
     Py.ready                              -> Promise（channel 就绪）
     Py.call(objName, method, payload)     -> Promise（自动 JSON + 拆信封 + 抛错）
     Py.on(objName, signalName, handler)   -> 取消订阅函数
     Py.app / Py.viewer / Py.settings / Py.shot  -> 原始 QObject
   约定：所有调用参数只传 JSON 字符串；信号 payload 为 §3.1/§3.2 的字段结构，
        若上游发的是信封（含 ok/data）则自动解包。
   ========================================================================== */
(function () {
  'use strict';

  var Letu = (window.Letu = window.Letu || {});

  function BridgeError(code, message, detail) {
    this.name = 'BridgeError';
    this.code = code || 'EINTERNAL';
    this.message = message || '调用失败';
    this.detail = detail || null;
    this.stack = new Error(this.message).stack;
  }
  BridgeError.prototype = Object.create(Error.prototype);
  BridgeError.prototype.constructor = BridgeError;

  var objects = {};
  var resolveReady = null;
  var rejectReady = null;
  var ready = new Promise(function (resolve, reject) {
    resolveReady = resolve;
    rejectReady = reject;
  });

  var channelErrorLogged = false;
  /** 连接等待上限：避免 transport 永远不注入时 setTimeout 无限重试、ready 永不 settle。 */
  var CONNECT_TIMEOUT_MS = 10000;
  var CONNECT_MAX_ATTEMPTS = 500;   // 20ms × 500 ≈ 10s
  var connectStart = 0;
  var connectAttempts = 0;
  var readySettled = false;
  var connectWatchdog = null;

  function clearConnectWatchdog() {
    if (connectWatchdog) {
      clearTimeout(connectWatchdog);
      connectWatchdog = null;
    }
  }

  function unwrap(raw) {
    var parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (err) {
      throw new BridgeError('EINTERNAL', '返回内容不是合法 JSON', String(err));
    }
    if (parsed && typeof parsed === 'object' && Object.prototype.hasOwnProperty.call(parsed, 'ok')) {
      if (parsed.ok !== true) {
        var error = parsed.error || {};
        throw new BridgeError(error.code, error.message, error.detail);
      }
      return parsed.data === null || parsed.data === undefined ? {} : parsed.data;
    }
    return parsed === null || parsed === undefined ? {} : parsed;
  }

  function connect() {
    if (readySettled) {
      return;
    }
    if (!connectStart) {
      connectStart = Date.now();
      // 总看门狗：transport 就绪但 QWebChannel 回调不返回时同样要 reject。
      connectWatchdog = setTimeout(function () {
        if (readySettled) {
          return;
        }
        readySettled = true;
        console.error('[bridge] QWebChannel 连接超过 ' + CONNECT_TIMEOUT_MS + 'ms，放弃等待');
        rejectReady(new BridgeError(
          'EINTERNAL', 'QWebChannel 连接超时', 'timeout ' + CONNECT_TIMEOUT_MS + 'ms'
        ));
      }, CONNECT_TIMEOUT_MS);
    }
    connectAttempts += 1;
    var elapsed = Date.now() - connectStart;
    if (elapsed >= CONNECT_TIMEOUT_MS || connectAttempts >= CONNECT_MAX_ATTEMPTS) {
      readySettled = true;
      clearConnectWatchdog();
      channelErrorLogged = true;
      console.error('[bridge] qt.webChannelTransport 等待超时（' + elapsed +
        'ms / ' + connectAttempts + ' 次），不再重试');
      rejectReady(new BridgeError(
        'EINTERNAL', 'QWebChannel 连接超时',
        'waited ' + elapsed + 'ms, ' + connectAttempts + ' attempts'
      ));
      return;
    }
    if (typeof QWebChannel === 'undefined' || typeof qt === 'undefined' || !qt.webChannelTransport) {
      if (!channelErrorLogged) {
        channelErrorLogged = true;
        console.info('[bridge] waiting for qt.webChannelTransport ...');
      }
      setTimeout(connect, 20);
      return;
    }
    try {
      new QWebChannel(qt.webChannelTransport, function (channel) {   // eslint-disable-line no-new
        if (readySettled) {
          return;
        }
        readySettled = true;
        clearConnectWatchdog();
        objects = channel.objects || {};
        Py.app = objects['py.app'] || null;
        Py.viewer = objects['py.viewer'] || null;
        Py.settings = objects['py.settings'] || null;
        Py.shot = objects['py.shot'] || null;
        resolveReady(Py);
      });
    } catch (err) {
      if (readySettled) {
        return;
      }
      readySettled = true;
      clearConnectWatchdog();
      rejectReady(new BridgeError('EINTERNAL', 'QWebChannel 初始化失败', String(err)));
    }
  }

  /**
   * 调用 Python 方法。
   * @param {'app'|'viewer'|'settings'|'shot'} name
   * @param {string} method
   * @param {object} [payload]
   * @returns {Promise<object>}
   */
  function call(name, method, payload) {
    return ready.then(function () {
      return new Promise(function (resolve, reject) {
        var target = objects['py.' + name];
        if (!target || typeof target[method] !== 'function') {
          reject(new BridgeError('EINTERNAL', '桥对象不可用: py.' + name + '.' + method));
          return;
        }
        var raw;
        try {
          raw = JSON.stringify(payload || {});
        } catch (err) {
          reject(new BridgeError('EPARAM', '参数无法序列化', String(err)));
          return;
        }
        target[method](raw, function (response) {
          try {
            resolve(unwrap(response));
          } catch (err) {
            reject(err);
          }
        });
      });
    });
  }

  /**
   * 订阅 Python 信号。
   * @returns {function} 取消订阅
   */
  function on(name, signalName, handler) {
    var cancelled = false;
    var unsubscribe = function () { cancelled = true; };
    ready.then(function () {
      if (cancelled) {
        return;
      }
      var target = objects['py.' + name];
      if (!target || !target[signalName] || typeof target[signalName].connect !== 'function') {
        console.warn('[bridge] 信号不存在: py.' + name + '.' + signalName);
        return;
      }
      var wrapped = function (raw) {
        var payload;
        try {
          payload = unwrap(raw);
        } catch (err) {
          console.warn('[bridge] 信号 payload 解析失败', signalName, err);
          return;
        }
        try {
          handler(payload);
        } catch (err) {
          console.error('[bridge] 信号处理异常', signalName, err);
          if (Py.app && Py.app.log) {
            call('app', 'log', { level: 'error', msg: 'signal handler: ' + signalName + ' ' + err });
          }
        }
      };
      target[signalName].connect(wrapped);
      unsubscribe = function () {
        cancelled = true;
        try {
          target[signalName].disconnect(wrapped);
        } catch (err) {
          /* 已断开则忽略 */
        }
      };
    }).catch(function (err) {
      console.warn('[bridge] on() 等待 ready 失败', signalName, err && err.message);
    });
    return unsubscribe;
  }

  var Py = {
    ready: ready,
    call: call,
    on: on,
    BridgeError: BridgeError,
    app: null,
    viewer: null,
    settings: null,
    shot: null,
    objects: objects
  };
  window.Py = Py;
  Letu.Py = Py;
  Letu.BridgeError = BridgeError;

  /* 全局兜底：前端异常上报到 Python 日志（arch §7.2 ④） */
  window.addEventListener('error', function (event) {
    var message = (event && event.message) || 'unknown error';
    console.error('[js] window.onerror', message, event && event.filename, event && event.lineno);
    if (Py.app && Py.app.log) {
      call('app', 'log', {
        level: 'error',
        msg: message + ' @' + ((event && event.filename) || '') + ':' + ((event && event.lineno) || 0)
      }).catch(function () {});
    }
  });

  window.addEventListener('unhandledrejection', function (event) {
    var reason = event && event.reason;
    var message = reason && (reason.message || reason.code) ? (reason.code + ' ' + reason.message) : String(reason);
    console.error('[js] unhandledrejection', message);
    if (Py.app && Py.app.log) {
      call('app', 'log', { level: 'error', msg: 'unhandled rejection: ' + message }).catch(function () {});
    }
  });

  connect();
})();
