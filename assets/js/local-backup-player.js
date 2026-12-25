/**
 * Local Backup HTML5 Video Player Shim for Local Development & Review (`localhost` / `127.0.0.1`).
 *
 * When previewing the Jekyll site locally (`ghrocker .` on `http://localhost:4000`) alongside
 * `python3 scripts/tag_clips.py review` or `python3 scripts/backup_clips.py --serve` (default
 * `http://127.0.0.1:8765`), this module probes `/api/backup-index` and mounts a drop-in
 * `YT.Player`-compatible HTML5 `<video>` player for any clip present in `./backup/`—avoiding
 * YouTube embeds and bot/cookie walls while transparently delegating unbacked-up clips (or
 * `💾 Local ⇄ ▶ YT` toggles and unsupported browser codecs) to the real YouTube IFrame API.
 *
 * No-op on production (`www.lindycollection.com`) unless `localStorage.lc_local_backup_server` is set.
 */
(function(root) {
  "use strict";

  var YT_IFRAME_API_SRC = "https://www.youtube.com/iframe_api";
  var DEFAULT_LOCAL_SERVER = "http://127.0.0.1:8765";
  var YOUTUBE_ID_RE = /^[A-Za-z0-9_-]{11}$/;

  var PLAYER_STATE = {
    UNSTARTED: -1,
    ENDED: 0,
    PLAYING: 1,
    PAUSED: 2,
    BUFFERING: 3,
    CUED: 5
  };

  function resolveBackupServerConfig() {
    var loc = (root && root.location) || {};
    var host = String(loc.hostname || "").toLowerCase();
    var isLoopback = (host === "localhost" || host === "127.0.0.1" || host === "[::1]");
    var override = null;
    try {
      if (root.localStorage) {
        override = root.localStorage.getItem("lc_local_backup_server");
      }
    } catch (e) {}

    if (override !== null && override !== undefined) {
      var trimmed = String(override).trim();
      if (!trimmed || /^(0|off|false|none)$/i.test(trimmed)) {
        return null;
      }
      return parseServerUrl(trimmed);
    }
    if (!isLoopback) {
      return null;
    }
    return parseServerUrl(DEFAULT_LOCAL_SERVER);
  }

  function parseServerUrl(rawUrl) {
    var cleaned = String(rawUrl || "").trim();
    var qIdx = cleaned.indexOf("?");
    var base = (qIdx >= 0 ? cleaned.slice(0, qIdx) : cleaned).replace(/\/+$/, "");
    var query = qIdx >= 0 ? cleaned.slice(qIdx) : "";
    return { base: base, query: query };
  }

  function injectRealYoutubeScript() {
    if (!root.document) return;
    if (root.document.querySelector && root.document.querySelector('script[src*="youtube.com/iframe_api"]')) {
      return;
    }
    var tag = root.document.createElement("script");
    tag.src = YT_IFRAME_API_SRC;
    var parent = root.document.head || root.document.body || root.document.documentElement;
    if (parent && parent.appendChild) {
      parent.appendChild(tag);
    }
  }

  function createHybridEnvironment(serverCfg, backupMap) {
    var RealYTPlayer = null;
    var realApiLoading = false;
    var realApiWaiters = [];
    var unsupportedVideoIds = {};

    function hasLocalBackup(videoId) {
      var vid = String(videoId || "").trim();
      return Boolean(vid && YOUTUBE_ID_RE.test(vid) && Object.prototype.hasOwnProperty.call(backupMap, vid));
    }

    function buildStreamUrl(videoId) {
      return serverCfg.base + "/api/backup-by-yt/" + encodeURIComponent(videoId) + (serverCfg.query || "");
    }

    function ensureRealYtPlayerClass(callback) {
      if (RealYTPlayer) {
        callback(RealYTPlayer);
        return;
      }
      realApiWaiters.push(callback);
      if (realApiLoading) {
        return;
      }
      realApiLoading = true;

      var savedReady = root.onYouTubeIframeAPIReady;
      var ourShimYT = root.YT;
      try {
        delete root.YT;
      } catch (e) {
        root.YT = undefined;
      }

      root.onYouTubeIframeAPIReady = function() {
        var realYT = root.YT;
        RealYTPlayer = (realYT && realYT.Player) ? realYT.Player : null;
        root.YT = ourShimYT;
        root.onYouTubeIframeAPIReady = savedReady;
        var waiters = realApiWaiters.splice(0);
        for (var i = 0; i < waiters.length; i++) {
          try { waiters[i](RealYTPlayer); } catch (err) {}
        }
      };

      injectRealYoutubeScript();
    }

    function HybridPlayer(targetOrId, options) {
      if (!(this instanceof HybridPlayer)) {
        return new HybridPlayer(targetOrId, options);
      }
      var self = this;
      var opts = options || {};
      var pVars = opts.playerVars || {};
      var evs = opts.events || {};

      var mountEl = (typeof targetOrId === "string" && root.document && root.document.getElementById)
        ? root.document.getElementById(targetOrId)
        : targetOrId;

      this._mountEl = mountEl;
      this._options = opts;
      this._events = evs;
      this._videoId = String(opts.videoId || "").trim();
      this._startSec = Math.max(0, Number(pVars.start) || 0);
      this._endSec = (pVars.end !== undefined && pVars.end !== null && Number(pVars.end) > 0) ? Number(pVars.end) : null;
      this._autoplay = Number(pVars.autoplay) === 1;
      this._playbackRate = 1;
      this._mode = "none"; // "local" | "youtube"
      this._videoEl = null;
      this._realPlayer = null;
      this._realReady = false;
      this._readyFired = false;
      this._toggleBtn = null;
      this._stageEl = null;
      this._endWatchTimer = null;

      this._prepareContainer();
      var initialMode = (hasLocalBackup(this._videoId) && !unsupportedVideoIds[this._videoId]) ? "local" : "youtube";
      this._activateMode(initialMode, false);
    }

    HybridPlayer.prototype._prepareContainer = function() {
      var el = this._mountEl;
      if (!el || !root.document) return;
      var parent = el.parentElement || el.parentNode;
      if (parent && parent.style && root.getComputedStyle) {
        try {
          if (root.getComputedStyle(parent).position === "static") {
            parent.style.position = "relative";
          }
        } catch (e) {}
      }
      if (el.style) {
        el.style.position = "absolute";
        el.style.top = "0";
        el.style.left = "0";
        el.style.width = "100%";
        el.style.height = "100%";
        el.style.background = "#000";
      }
      el.innerHTML = "";

      var stage = root.document.createElement("div");
      if (stage.style) {
        stage.style.width = "100%";
        stage.style.height = "100%";
        stage.style.position = "relative";
      }
      el.appendChild(stage);
      this._stageEl = stage;

      var btn = root.document.createElement("button");
      btn.type = "button";
      if (btn.style) {
        btn.style.position = "absolute";
        btn.style.top = "8px";
        btn.style.right = "8px";
        btn.style.zIndex = "15";
        btn.style.padding = "3px 8px";
        btn.style.fontSize = "11px";
        btn.style.fontWeight = "600";
        btn.style.borderRadius = "999px";
        btn.style.border = "1px solid rgba(255,255,255,0.35)";
        btn.style.background = "rgba(15,23,42,0.82)";
        btn.style.color = "#f8fafc";
        btn.style.cursor = "pointer";
      }
      var self = this;
      btn.onclick = function(ev) {
        if (ev && ev.stopPropagation) ev.stopPropagation();
        var curTime = self.getCurrentTime();
        if (curTime > 0) self._startSec = curTime;
        var next = self._mode === "local" ? "youtube" : "local";
        self._activateMode(next, true);
      };
      el.appendChild(btn);
      this._toggleBtn = btn;
      this._refreshToggleBtn();
    };

    HybridPlayer.prototype._refreshToggleBtn = function() {
      if (!this._toggleBtn) return;
      var avail = hasLocalBackup(this._videoId);
      this._toggleBtn.hidden = !avail;
      if (this._toggleBtn.style) {
        this._toggleBtn.style.display = avail ? "inline-block" : "none";
      }
      if (this._mode === "local") {
        this._toggleBtn.textContent = "💾 Local ⇄ YT";
        this._toggleBtn.title = "Playing local ./backup/ file — click to switch to YouTube embed";
      } else {
        this._toggleBtn.textContent = "▶ YT ⇄ Local";
        this._toggleBtn.title = "Playing YouTube embed — click to switch to local ./backup/ file";
      }
    };

    HybridPlayer.prototype._fireReadyOnce = function() {
      if (this._readyFired) return;
      this._readyFired = true;
      if (typeof this._events.onReady === "function") {
        try { this._events.onReady({ target: this }); } catch (e) {}
      }
    };

    HybridPlayer.prototype._fireStateChange = function(stateCode) {
      if (typeof this._events.onStateChange === "function") {
        try { this._events.onStateChange({ data: stateCode, target: this }); } catch (e) {}
      }
    };

    HybridPlayer.prototype._teardownCurrent = function() {
      if (this._endWatchTimer) {
        clearInterval(this._endWatchTimer);
        this._endWatchTimer = null;
      }
      if (this._videoEl) {
        try {
          this._videoEl.onerror = null;
          this._videoEl.onloadedmetadata = null;
          this._videoEl.onplay = null;
          this._videoEl.onpause = null;
          this._videoEl.onended = null;
          this._videoEl.pause();
          this._videoEl.removeAttribute("src");
          if (this._videoEl.load) this._videoEl.load();
        } catch (e) {}
        this._videoEl = null;
      }
      if (this._realPlayer) {
        try {
          if (typeof this._realPlayer.destroy === "function") this._realPlayer.destroy();
        } catch (e) {}
        this._realPlayer = null;
        this._realReady = false;
      }
      if (this._stageEl) {
        this._stageEl.innerHTML = "";
      }
    };

    HybridPlayer.prototype._activateMode = function(targetMode, autoPlayOnSwitch) {
      var self = this;
      this._teardownCurrent();

      if (targetMode === "local" && hasLocalBackup(this._videoId) && root.document) {
        this._mode = "local";
        this._refreshToggleBtn();

        var vid = root.document.createElement("video");
        vid.controls = true;
        vid.playsInline = true;
        vid.preload = "metadata";
        if (vid.setAttribute) {
          vid.setAttribute("playsinline", "");
        }
        if (vid.style) {
          vid.style.width = "100%";
          vid.style.height = "100%";
          vid.style.display = "block";
          vid.style.background = "#000";
          vid.style.objectFit = "contain";
        }

        vid.onerror = function() {
          var code = (vid.error && vid.error.code) || 0;
          if (code === 1) return; // MEDIA_ERR_ABORTED
          if (code === 3 || code === 4) {
            unsupportedVideoIds[self._videoId] = true;
          }
          self._activateMode("youtube", autoPlayOnSwitch || self._autoplay);
        };

        vid.onloadedmetadata = function() {
          if (self._startSec > 0) {
            try { vid.currentTime = self._startSec; } catch (e) {}
          }
          if (self._playbackRate !== 1) {
            try { vid.playbackRate = self._playbackRate; } catch (e) {}
          }
          self._fireReadyOnce();
          if (autoPlayOnSwitch || self._autoplay) {
            try {
              var p = vid.play();
              if (p && typeof p.catch === "function") p.catch(function() {});
            } catch (e) {}
          } else {
            self._fireStateChange(PLAYER_STATE.CUED);
          }
        };

        vid.onplay = function() { self._fireStateChange(PLAYER_STATE.PLAYING); };
        vid.onwaiting = function() { self._fireStateChange(PLAYER_STATE.BUFFERING); };
        vid.onpause = function() {
          if (!vid.ended) self._fireStateChange(PLAYER_STATE.PAUSED);
        };
        vid.onended = function() { self._fireStateChange(PLAYER_STATE.ENDED); };

        this._endWatchTimer = setInterval(function() {
          if (!self._videoEl || self._endSec === null) return;
          if (!self._videoEl.paused && self._videoEl.currentTime >= self._endSec) {
            self._videoEl.pause();
            self._fireStateChange(PLAYER_STATE.ENDED);
          }
        }, 200);

        this._videoEl = vid;
        if (this._stageEl) this._stageEl.appendChild(vid);
        vid.src = buildStreamUrl(this._videoId);
        if (vid.load) vid.load();
        return;
      }

      this._mode = "youtube";
      this._refreshToggleBtn();
      if (!this._stageEl || !root.document) return;

      var innerTarget = root.document.createElement("div");
      var innerId = ((this._mountEl && this._mountEl.id) ? this._mountEl.id : "lc_yt") + "_real";
      innerTarget.id = innerId;
      if (innerTarget.style) {
        innerTarget.style.width = "100%";
        innerTarget.style.height = "100%";
      }
      this._stageEl.appendChild(innerTarget);

      var expectedVid = this._videoId;
      ensureRealYtPlayerClass(function(RealPlayerCls) {
        if (self._mode !== "youtube" || self._videoId !== expectedVid || !RealPlayerCls) return;
        var baseVars = {};
        var origVars = self._options.playerVars || {};
        for (var k in origVars) {
          if (Object.prototype.hasOwnProperty.call(origVars, k)) baseVars[k] = origVars[k];
        }
        if (self._startSec > 0) baseVars.start = Math.floor(self._startSec);
        if (autoPlayOnSwitch) baseVars.autoplay = 1;

        self._realPlayer = new RealPlayerCls(innerTarget, {
          width: "100%",
          height: "100%",
          videoId: self._videoId,
          playerVars: baseVars,
          events: {
            onReady: function() {
              self._realReady = true;
              if (self._playbackRate !== 1 && self._realPlayer && typeof self._realPlayer.setPlaybackRate === "function") {
                self._realPlayer.setPlaybackRate(self._playbackRate);
              }
              if (self._startSec > 0 && self._realPlayer && typeof self._realPlayer.seekTo === "function") {
                self._realPlayer.seekTo(self._startSec, true);
              }
              if (autoPlayOnSwitch && self._realPlayer && typeof self._realPlayer.playVideo === "function") {
                self._realPlayer.playVideo();
              }
              self._fireReadyOnce();
            },
            onStateChange: function(ev) {
              self._fireStateChange(ev.data);
            },
            onError: function(ev) {
              if (typeof self._events.onError === "function") {
                try { self._events.onError({ data: ev.data, target: self }); } catch (e) {}
              }
            }
          }
        });
      });
    };

    HybridPlayer.prototype._switchVideo = function(arg, startSeconds, autoPlay) {
      var nextId = "";
      var nextStart = Number(startSeconds) || 0;
      var nextEnd = null;
      if (arg && typeof arg === "object") {
        nextId = String(arg.videoId || "").trim();
        nextStart = Number(arg.startSeconds) || 0;
        if (arg.endSeconds !== undefined && arg.endSeconds !== null && Number(arg.endSeconds) > 0) {
          nextEnd = Number(arg.endSeconds);
        }
      } else {
        nextId = String(arg || "").trim();
      }
      if (!nextId) return;

      this._videoId = nextId;
      this._startSec = Math.max(0, nextStart);
      this._endSec = nextEnd;
      this._autoplay = Boolean(autoPlay);

      var wantLocal = hasLocalBackup(nextId) && !unsupportedVideoIds[nextId];
      if (wantLocal) {
        if (this._mode === "local" && this._videoEl) {
          this._refreshToggleBtn();
          this._videoEl.src = buildStreamUrl(nextId);
          if (this._videoEl.load) this._videoEl.load();
          return;
        }
        this._activateMode("local", Boolean(autoPlay));
        return;
      }

      if (this._mode === "youtube" && this._realPlayer && this._realReady) {
        this._refreshToggleBtn();
        var method = autoPlay ? "loadVideoById" : "cueVideoById";
        if (typeof this._realPlayer[method] === "function") {
          var payload = { videoId: nextId, startSeconds: this._startSec };
          if (nextEnd !== null) payload.endSeconds = nextEnd;
          this._realPlayer[method](payload);
          return;
        }
      }
      this._activateMode("youtube", Boolean(autoPlay));
    };

    HybridPlayer.prototype.cueVideoById = function(arg, startSeconds) {
      this._switchVideo(arg, startSeconds, false);
    };

    HybridPlayer.prototype.loadVideoById = function(arg, startSeconds) {
      this._switchVideo(arg, startSeconds, true);
    };

    HybridPlayer.prototype.playVideo = function() {
      if (this._mode === "local" && this._videoEl) {
        try {
          var p = this._videoEl.play();
          if (p && typeof p.catch === "function") p.catch(function() {});
        } catch (e) {}
        return;
      }
      if (this._realPlayer && typeof this._realPlayer.playVideo === "function") {
        this._realPlayer.playVideo();
      }
    };

    HybridPlayer.prototype.pauseVideo = function() {
      if (this._mode === "local" && this._videoEl) {
        try { this._videoEl.pause(); } catch (e) {}
        return;
      }
      if (this._realPlayer && typeof this._realPlayer.pauseVideo === "function") {
        this._realPlayer.pauseVideo();
      }
    };

    HybridPlayer.prototype.stopVideo = function() {
      this.pauseVideo();
      this.seekTo(0, true);
    };

    HybridPlayer.prototype.seekTo = function(seconds, allowSeekAhead) {
      var target = Math.max(0, Number(seconds) || 0);
      this._startSec = target;
      if (this._mode === "local" && this._videoEl) {
        try { this._videoEl.currentTime = target; } catch (e) {}
        return;
      }
      if (this._realPlayer && typeof this._realPlayer.seekTo === "function") {
        this._realPlayer.seekTo(target, allowSeekAhead !== false);
      }
    };

    HybridPlayer.prototype.getCurrentTime = function() {
      if (this._mode === "local" && this._videoEl) {
        return (!isNaN(this._videoEl.currentTime) && this._videoEl.currentTime >= 0) ? this._videoEl.currentTime : 0;
      }
      if (this._realPlayer && typeof this._realPlayer.getCurrentTime === "function") {
        return this._realPlayer.getCurrentTime() || 0;
      }
      return 0;
    };

    HybridPlayer.prototype.getDuration = function() {
      if (this._mode === "local" && this._videoEl) {
        return (!isNaN(this._videoEl.duration) && isFinite(this._videoEl.duration)) ? this._videoEl.duration : 0;
      }
      if (this._realPlayer && typeof this._realPlayer.getDuration === "function") {
        return this._realPlayer.getDuration() || 0;
      }
      return 0;
    };

    HybridPlayer.prototype.getPlayerState = function() {
      if (this._mode === "local" && this._videoEl) {
        if (this._videoEl.ended) return PLAYER_STATE.ENDED;
        if (this._videoEl.paused) {
          return this._videoEl.readyState > 0 ? PLAYER_STATE.PAUSED : PLAYER_STATE.CUED;
        }
        return PLAYER_STATE.PLAYING;
      }
      if (this._realPlayer && typeof this._realPlayer.getPlayerState === "function") {
        return this._realPlayer.getPlayerState();
      }
      return PLAYER_STATE.UNSTARTED;
    };

    HybridPlayer.prototype.setPlaybackRate = function(rate) {
      var num = Number(rate) || 1;
      this._playbackRate = num;
      if (this._mode === "local" && this._videoEl) {
        try { this._videoEl.playbackRate = num; } catch (e) {}
        return;
      }
      if (this._realPlayer && typeof this._realPlayer.setPlaybackRate === "function") {
        this._realPlayer.setPlaybackRate(num);
      }
    };

    HybridPlayer.prototype.getPlaybackRate = function() {
      if (this._mode === "local" && this._videoEl) {
        return this._videoEl.playbackRate || this._playbackRate || 1;
      }
      if (this._realPlayer && typeof this._realPlayer.getPlaybackRate === "function") {
        return this._realPlayer.getPlaybackRate() || 1;
      }
      return this._playbackRate || 1;
    };

    HybridPlayer.prototype.getAvailablePlaybackRates = function() {
      return [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2];
    };

    HybridPlayer.prototype.getVideoData = function() {
      if (this._mode === "youtube" && this._realPlayer && typeof this._realPlayer.getVideoData === "function") {
        return this._realPlayer.getVideoData();
      }
      return { video_id: this._videoId, title: "", author: "" };
    };

    HybridPlayer.prototype.mute = function() {
      if (this._mode === "local" && this._videoEl) { this._videoEl.muted = true; return; }
      if (this._realPlayer && typeof this._realPlayer.mute === "function") this._realPlayer.mute();
    };

    HybridPlayer.prototype.unMute = function() {
      if (this._mode === "local" && this._videoEl) { this._videoEl.muted = false; return; }
      if (this._realPlayer && typeof this._realPlayer.unMute === "function") this._realPlayer.unMute();
    };

    HybridPlayer.prototype.isMuted = function() {
      if (this._mode === "local" && this._videoEl) return Boolean(this._videoEl.muted);
      if (this._realPlayer && typeof this._realPlayer.isMuted === "function") return this._realPlayer.isMuted();
      return false;
    };

    HybridPlayer.prototype.setVolume = function(vol) {
      var clamped = Math.max(0, Math.min(100, Number(vol) || 0));
      if (this._mode === "local" && this._videoEl) { this._videoEl.volume = clamped / 100; return; }
      if (this._realPlayer && typeof this._realPlayer.setVolume === "function") this._realPlayer.setVolume(clamped);
    };

    HybridPlayer.prototype.getVolume = function() {
      if (this._mode === "local" && this._videoEl) return Math.round((this._videoEl.volume || 0) * 100);
      if (this._realPlayer && typeof this._realPlayer.getVolume === "function") return this._realPlayer.getVolume();
      return 100;
    };

    HybridPlayer.prototype.getIframe = function() {
      if (this._mode === "local" && this._videoEl) return this._videoEl;
      if (this._realPlayer && typeof this._realPlayer.getIframe === "function") return this._realPlayer.getIframe();
      return this._mountEl;
    };

    HybridPlayer.prototype.destroy = function() {
      this._teardownCurrent();
      if (this._mountEl) this._mountEl.innerHTML = "";
    };

    return {
      Player: HybridPlayer,
      PlayerState: PLAYER_STATE,
      loaded: 1,
      _isLocalBackupShim: true,
      _hasLocalBackup: hasLocalBackup
    };
  }

  function bootstrap() {
    var serverCfg = resolveBackupServerConfig();
    if (!serverCfg || typeof root.fetch !== "function") {
      injectRealYoutubeScript();
      return;
    }

    var timedOut = false;
    var controller = (typeof root.AbortController === "function") ? new root.AbortController() : null;
    var timer = setTimeout(function() {
      timedOut = true;
      if (controller) {
        try { controller.abort(); } catch (e) {}
      }
    }, 450);

    var fetchOpts = controller ? { signal: controller.signal } : {};
    root.fetch(serverCfg.base + "/api/backup-index" + (serverCfg.query || ""), fetchOpts)
      .then(function(resp) {
        clearTimeout(timer);
        if (!resp || !resp.ok) throw new Error("backup index unavailable");
        return resp.json();
      })
      .then(function(data) {
        var backups = (data && data.backups) || {};
        var count = (data && typeof data.count === "number") ? data.count : Object.keys(backups).length;
        if (count <= 0) {
          injectRealYoutubeScript();
          return;
        }
        root.YT = createHybridEnvironment(serverCfg, backups);
        if (typeof root.onYouTubeIframeAPIReady === "function") {
          root.onYouTubeIframeAPIReady();
        }
      })
      .catch(function() {
        clearTimeout(timer);
        if (!timedOut) {
          // Connection refused or non-200 — fall back immediately to standard YouTube IFrame API
        }
        injectRealYoutubeScript();
      });
  }

  root.LindyLocalBackupPlayer = {
    PLAYER_STATE: PLAYER_STATE,
    resolveBackupServerConfig: resolveBackupServerConfig,
    createHybridEnvironment: createHybridEnvironment
  };

  // Skip auto-bootstrapping inside headless unit test runners that set `_LC_SKIP_LOCAL_BACKUP_AUTOBOOT`
  if (!root._LC_SKIP_LOCAL_BACKUP_AUTOBOOT) {
    bootstrap();
  }
})(typeof window !== "undefined" ? window : this);
