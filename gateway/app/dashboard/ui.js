/* Theme: follows the system until the person picks one, then remembers the choice. */
(function () {
  var root = document.documentElement, key = "tomato_theme";
  try { var saved = localStorage.getItem(key); if (saved) root.dataset.theme = saved; } catch (e) {}
  window.toggleTheme = function () {
    var dark = (root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
    root.dataset.theme = dark ? "light" : "dark";
    try { localStorage.setItem(key, root.dataset.theme); } catch (e) {}
  };
})();

/* Buttons that show a spinner while their work runs, toast messages and skeleton placeholders. */
window.busy = async function (button, work) {
  if (button.classList.contains("busy")) return;
  button.classList.add("busy"); button.disabled = true;
  try { return await work(); } finally { button.classList.remove("busy"); button.disabled = false; }
};
window.toast = function (text, kind) {
  var box = document.getElementById("toasts");
  if (!box) { box = document.createElement("div"); box.id = "toasts"; box.className = "toasts"; box.setAttribute("role", "status"); document.body.appendChild(box); }
  var item = document.createElement("div"); item.className = "toast " + (kind || ""); item.textContent = text; box.appendChild(item);
  setTimeout(function () { item.remove(); }, 3500);
};
window.skeletonCards = function (box, count) {
  box.replaceChildren();
  for (var i = 0; i < count; i++) {
    var card = document.createElement("div"); card.className = "card";
    card.innerHTML = '<div class="ico skeleton"></div><div style="flex:1"><div class="skeleton" style="height:20px;width:60%;margin-bottom:6px"></div><div class="skeleton" style="height:11px;width:80%"></div></div>';
    box.appendChild(card);
  }
};
window.skeletonTable = function (table, columns, rows) {
  table.replaceChildren();
  for (var r = 0; r <= rows; r++) {
    var tr = table.insertRow();
    for (var c = 0; c < columns; c++) {
      var cell = r ? tr.insertCell() : tr.appendChild(document.createElement("th")), bar = document.createElement("div");
      bar.className = "skeleton"; bar.style.height = r ? "14px" : "10px"; bar.style.width = (40 + ((r * 7 + c * 13) % 45)) + "%"; cell.appendChild(bar);
    }
  }
};
