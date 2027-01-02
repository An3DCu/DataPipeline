// Shows the numbers of the pay chart beside the pointer or the focused row.
const tip = document.createElement("div");
tip.className = "tip";
tip.hidden = true;
document.body.append(tip);

function show(row, x) {
  const { lower, middle, upper, paid } = row.dataset;
  const ads = paid === "1" ? "ad" : "ads";
  tip.textContent = `${lower} to ${upper}. The middle is ${middle}. ${paid} ${ads}.`;
  tip.hidden = false;
  const box = row.getBoundingClientRect();
  const most = document.documentElement.clientWidth - tip.offsetWidth - 8;
  tip.style.left = `${Math.max(8, Math.min(x - tip.offsetWidth / 2, most))}px`;
  tip.style.top = `${window.scrollY + box.top - tip.offsetHeight - 4}px`;
}

function hide() {
  tip.hidden = true;
}

for (const row of document.querySelectorAll(".pay [data-middle]")) {
  row.addEventListener("pointermove", (event) => show(row, event.clientX));
  row.addEventListener("pointerleave", hide);
  row.addEventListener("focus", () => {
    const dot = row.querySelector("circle").getBoundingClientRect();
    show(row, dot.left + dot.width / 2);
  });
  row.addEventListener("blur", hide);
}
document.addEventListener("keydown", (event) => event.key === "Escape" && hide());
