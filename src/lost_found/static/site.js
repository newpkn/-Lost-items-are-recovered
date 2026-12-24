const section = document.querySelector("main").dataset.section;
for (const link of document.querySelectorAll("[data-page]")) {
  if (link.dataset.page === section) {
    link.classList.add("active");
    link.setAttribute("aria-current", "page");
  }
}
const menu = document.querySelector(".menu");
const nav = document.querySelector("#navigation");
function toggleNav(open) {
  nav.classList.toggle("open", open);
  menu.setAttribute("aria-expanded", String(open));
}
menu.addEventListener("click", () => toggleNav(!nav.classList.contains("open")));
document.addEventListener("keydown", event => {
  if (event.key === "Escape") toggleNav(false);
});
document.addEventListener("click", event => {
  if (!event.target.closest(".top")) toggleNav(false);
});
document.querySelector("[data-filters]")?.addEventListener("click", event => {
  const box = document.querySelector("#filterbox");
  box.hidden = !box.hidden;
  event.currentTarget.setAttribute("aria-expanded", String(!box.hidden));
});
for (const button of document.querySelectorAll("[data-kind]")) {
  button.addEventListener("click", () => {
    button.form.elements.kind.value = button.dataset.kind;
    button.form.requestSubmit();
  });
}
for (const button of document.querySelectorAll("[data-show]")) {
  button.addEventListener("click", () => {
    const field = button.previousElementSibling;
    const show = field.type === "password";
    field.type = show ? "text" : "password";
    button.querySelector("use").setAttribute("href", "/static/icons.svg#" + (show ? "EyeOff" : "Eye"));
    button.setAttribute("aria-label", show ? "ซ่อนรหัสผ่าน" : "แสดงรหัสผ่าน");
  });
}
document.addEventListener("submit", event => {
  const message = event.submitter?.dataset.confirm || event.target.dataset.confirm;
  if (message && !window.confirm(message)) {
    event.preventDefault();
    return;
  }
  // Disable after the browser has collected the data, so the clicked button's value is sent.
  setTimeout(() => {
    if (event.defaultPrevented) return;
    for (const control of event.target.elements) {
      if (control.type === "submit" && !control.disabled) {
        control.disabled = true;
        control.dataset.sent = "";
      }
    }
  }, 0);
});
// Coming back with the Back button can restore the page with its buttons still disabled.
window.addEventListener("pageshow", () => {
  for (const control of document.querySelectorAll("[data-sent]")) {
    control.disabled = false;
    delete control.dataset.sent;
  }
});
for (const file of document.querySelectorAll(".upload")) {
  let preview;
  file.addEventListener("change", () => {
    if (preview) { URL.revokeObjectURL(preview.src); preview.remove(); }
    if (!file.files[0]) return;
    preview = document.createElement("img");
    preview.className = "preview";
    preview.alt = "ตัวอย่างรูปที่เลือก";
    preview.src = URL.createObjectURL(file.files[0]);
    file.after(preview);
  });
}
for (const box of document.querySelectorAll(".choice")) {
  const list = box.querySelector("select"), other = box.querySelector("input");
  const update = () => {
    other.required = list.value === "__other__";
    other.closest(".field").hidden = !other.required;
  };
  list.addEventListener("change", () => { update(); if (other.required) other.focus(); });
  window.addEventListener("pageshow", update);
  update();
}
const chat = document.querySelector("#chat-log");
if (chat) {
  chat.scrollTop = chat.scrollHeight;
  let active = Date.now();
  // No "scroll": the page scrolls itself when a message arrives, and that is not the person.
  for (const name of ["pointerdown", "pointermove", "wheel", "touchmove", "keydown", "focus"]) {
    window.addEventListener(name, () => { active = Date.now(); }, { passive: true, capture: true });
  }
  setInterval(async () => {
    // Each request renews the session, so stop when the person is away (NFR-1.9).
    if (document.hidden || Date.now() - active > 60000) return;
    try {
      const reply = await fetch(location.pathname);
      if (!reply.ok) return;
      const fresh = new DOMParser().parseFromString(await reply.text(), "text/html").querySelector("#chat-log");
      if (!fresh) { location.reload(); return; }
      if (fresh.innerHTML === chat.innerHTML) return;
      const atEnd = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 60;
      chat.innerHTML = fresh.innerHTML;
      if (atEnd) chat.scrollTop = chat.scrollHeight;
    } catch { /* Offline; try again at the next turn. */ }
  }, 5000);
}
