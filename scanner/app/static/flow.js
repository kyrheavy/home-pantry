// The scan screen's states: scanning, card, sending, result.
(function (root) {
  const IGNORE_MS = 2500;

  function createFlow() {
    let state = "scanning";
    let code = null;
    let card = 0;
    let ignored = null;
    const newToken = () => Date.now().toString(36) + "-" + Math.random().toString(36).slice(2);

    return {
      get state() { return state; },
      get code() { return code; },
      get card() { return card; },
      // nowMs is given for camera reads only; typed codes are never ignored.
      read(next, nowMs) {
        if (state !== "scanning") return false;
        if (nowMs !== undefined && ignored && ignored.code === next && nowMs < ignored.until) {
          return false;
        }
        code = next;
        card += 1;
        state = "card";
        return true;
      },
      startSend() {
        if (state !== "card") return null;
        state = "sending";
        return newToken();
      },
      back() { if (state === "sending") state = "card"; },
      done() { if (state === "sending") state = "result"; },
      next(nowMs) {
        if (code !== null) ignored = { code, until: nowMs + IGNORE_MS };
        code = null;
        state = "scanning";
      },
    };
  }

  if (typeof module !== "undefined") module.exports = { createFlow };
  else root.createFlow = createFlow;
})(this);
