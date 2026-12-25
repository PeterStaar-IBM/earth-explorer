// A list that comes in pages: "Show more" below it, and a notice when the list changed after it was loaded.
// The view keeps what it shows until you refresh it.
function createListPager(list, { onMore, onRefresh }) {
  const box = document.createElement("div");
  box.className = "list-pager";
  const notice = document.createElement("p");
  notice.className = "model-detail";
  notice.hidden = true;
  const refresh = document.createElement("button");
  refresh.type = "button";
  refresh.className = "text-button";
  refresh.textContent = "Refresh";
  refresh.addEventListener("click", () => onRefresh());
  notice.append("New items · ", refresh);
  const more = document.createElement("button");
  more.type = "button";
  more.className = "text-button";
  more.textContent = "Show more";
  more.hidden = true;
  more.addEventListener("click", async () => {
    more.disabled = true;
    try {
      await onMore(cursor);
    } finally {
      more.disabled = false;
    }
  });
  box.append(notice, more);
  list.after(box);
  let cursor = null;

  return {
    // What the backend said of the page that was just drawn. The first page starts again.
    update({ has_more: hasMore, next_cursor: next, changed }, first) {
      cursor = next;
      more.hidden = !hasMore;
      notice.hidden = first || !changed;
    },
    get hasMore() {
      return !more.hidden;
    },
  };
}

if (typeof module !== "undefined") {
  module.exports = { createListPager };
}
