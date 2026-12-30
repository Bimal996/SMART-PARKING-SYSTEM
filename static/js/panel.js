/* Driver / staff panel: slide-in sidebar on small screens + table labels for the card layout. */
(function () {
  var opener = document.querySelector("[data-panel-open]");
  var side = document.getElementById("panel-side");
  var backdrop = document.querySelector(".panel-backdrop");
  if (!opener || !side) return;

  function set(open) {
    document.body.classList.toggle("panel-open", open);
    backdrop.hidden = !open;
    opener.setAttribute("aria-expanded", String(open));
  }
  opener.addEventListener("click", function () {
    set(true);
    setTimeout(function () { side.querySelector("[data-panel-close]").focus(); }, 30);
  });
  document.querySelectorAll("[data-panel-close]").forEach(function (el) {
    el.addEventListener("click", function () { set(false); opener.focus(); });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && document.body.classList.contains("panel-open")) { set(false); opener.focus(); }
  });
  side.querySelector("[data-bs-toggle='modal']").addEventListener("click", function () { set(false); });
  window.matchMedia("(min-width: 992px)").addEventListener("change", function () { set(false); });

  document.querySelectorAll("table.sp-table, table.portal-table").forEach(function (table) {
    var titles = [].map.call(table.querySelectorAll("thead th"), function (th) { return th.textContent.trim(); });
    table.querySelectorAll("tbody tr").forEach(function (row) {
      [].forEach.call(row.children, function (cell, i) {
        if (titles[i] && !cell.hasAttribute("colspan")) cell.setAttribute("data-label", titles[i]);
      });
    });
  });
})();
