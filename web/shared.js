// Small helpers both screens use. No libraries.

var TG = (function () {
  var config = window.TRUST_GAP;

  function $(id) { return document.getElementById(id); }

  // Scale the fixed 1600 by 900 stage to fit the window, centered.
  function fitStage() {
    function fit() {
      var s = Math.min(window.innerWidth / 1600, window.innerHeight / 900);
      var el = $("stage");
      el.style.transform = "scale(" + s + ")";
      el.style.left = Math.max(0, (window.innerWidth - 1600 * s) / 2) + "px";
      el.style.top = Math.max(0, (window.innerHeight - 900 * s) / 2) + "px";
    }
    window.addEventListener("resize", fit);
    fit();
  }

  // One request to the API. Resolves to {status, body}. A network failure
  // resolves to status 0, so callers handle "unreachable" like any other
  // answer and nothing is left hanging on an unhandled error.
  //
  // A request that gets no answer is given up on after 25 seconds, and that
  // counts as unreachable too. Without this, a connection that stalls part
  // way never answers at all, and the button that was waiting on it stays
  // dead until the page is reloaded. 25 seconds is longer than the 20 the
  // API itself allows, so a slow answer is never cut off by mistake.
  var REQUEST_TIMEOUT_MS = 25000;

  function call(method, path, body) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, REQUEST_TIMEOUT_MS);
    var options = { method: method, cache: "no-store", signal: controller.signal };
    if (body !== undefined) {
      options.headers = { "content-type": "application/json" };
      options.body = JSON.stringify(body);
    }
    return fetch(config.api + path, options)
      .then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (json) {
          return { status: response.status, body: json };
        });
      })
      .catch(function () { return { status: 0, body: {} }; })
      .then(function (answer) { clearTimeout(timer); return answer; });
  }

  // Seconds, one decimal, never negative.
  function seconds(ms) { return (Math.max(0, ms) / 1000).toFixed(1); }

  function plural(count, one, many) { return count + " " + (count === 1 ? one : many); }

  return { $: $, config: config, fitStage: fitStage, call: call, seconds: seconds, plural: plural };
})();
