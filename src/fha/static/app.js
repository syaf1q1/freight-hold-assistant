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

// Filter the visible ticket view without fetching or exposing other tickets.
(function () {
  var search = document.getElementById("ticket-search");
  if (!search) return;
  var tickets = Array.from(document.querySelectorAll("[data-ticket]"), function (row) {
    return { row: row, text: row.textContent.toLowerCase() };
  });
  var count = document.querySelector("[data-ticket-count]");
  var empty = document.querySelector("[data-empty-search]");

  function filter() {
    var query = search.value.trim().toLowerCase();
    var visible = 0;
    tickets.forEach(function (ticket) {
      ticket.row.hidden = !ticket.text.includes(query);
      if (!ticket.row.hidden) visible += 1;
    });
    count.textContent = visible + (visible === 1 ? " ticket" : " tickets");
    empty.hidden = visible !== 0;
  }

  search.parentElement.hidden = false;
  search.addEventListener("input", filter);
  filter();
})();
