// Keep the "waiting for approval" badge current while staff work (no page reload needed).
(function () {
  var badge = document.getElementById("pending-badge");
  if (!badge) return;
  var base = document.title.replace(/^\(\d+\) /, "");
  function show(n) {
    badge.textContent = n;
    badge.hidden = n === 0;
    document.title = (n ? "(" + n + ") " : "") + base;
  }
  function refresh() {
    fetch("/api/pending", {credentials: "same-origin"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) show(d.pending); })
      .catch(function () {});
  }
  show(parseInt(badge.textContent || "0", 10));
  setInterval(refresh, 30000);
})();
