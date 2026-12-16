// The views on the left, and the divider between them and the chat.
const layout = (() => {
  const CHAT_WIDTH_KEY = "chat-width";
  const DEFAULT_CHAT_WIDTH = 360;
  const MIN_CHAT_WIDTH = 280;
  const MIN_VIEW_WIDTH = 360;
  const KEY_STEP = 24;

  const shell = document.querySelector(".app-shell");
  const divider = document.getElementById("divider");
  const views = [...document.querySelectorAll(".view")];

  function showView(name) {
    for (const view of views) {
      // The globe stays laid out while hidden, so that it keeps its size and camera.
      view.classList.toggle("hidden-view", view.id !== `${name}-view`);
    }
  }

  let wanted = DEFAULT_CHAT_WIDTH;

  function applyChatWidth() {
    const max = Math.max(MIN_CHAT_WIDTH, window.innerWidth - MIN_VIEW_WIDTH);
    const width = Math.round(Math.min(max, Math.max(MIN_CHAT_WIDTH, wanted)));
    shell.style.setProperty("--chat-width", `${width}px`);
    divider.setAttribute("aria-valuemin", MIN_CHAT_WIDTH);
    divider.setAttribute("aria-valuemax", max);
    divider.setAttribute("aria-valuenow", width);
    return width;
  }

  function setChatWidth(width) {
    wanted = width;
    wanted = applyChatWidth();
    try {
      localStorage.setItem(CHAT_WIDTH_KEY, String(wanted));
    } catch {
      // The width is then only kept until the app closes.
    }
  }

  divider.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    divider.focus();
    divider.setPointerCapture(event.pointerId);
  });
  divider.addEventListener("pointermove", (event) => {
    if (divider.hasPointerCapture(event.pointerId)) {
      setChatWidth(window.innerWidth - event.clientX);
    }
  });
  divider.addEventListener("dblclick", () => setChatWidth(DEFAULT_CHAT_WIDTH));
  divider.addEventListener("keydown", (event) => {
    const direction = { ArrowLeft: 1, ArrowRight: -1 }[event.key];
    if (direction) {
      event.preventDefault();
      setChatWidth(applyChatWidth() + direction * KEY_STEP);
    }
  });
  window.addEventListener("resize", applyChatWidth);

  try {
    wanted = Number(localStorage.getItem(CHAT_WIDTH_KEY)) || DEFAULT_CHAT_WIDTH;
  } catch {
    // Use the default width.
  }
  applyChatWidth();

  return { showView };
})();
