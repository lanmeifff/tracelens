// TraceLens console — 极少量原生交互，核心数据全部服务端渲染。
const copyText = async (text) => {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
};

document.querySelectorAll("[data-copy]").forEach((button) => {
  button.addEventListener("click", async () => {
    const value = button.dataset.copy;
    if (!value) return;
    const ok = await copyText(value);
    const original = button.textContent;
    button.textContent = ok ? "已复制 ✓" : "复制失败";
    setTimeout(() => {
      button.textContent = original;
    }, 1400);
  });
});

// 按 "/" 聚焦搜索框
document.addEventListener("keydown", (event) => {
  if (event.key !== "/" || event.metaKey || event.ctrlKey) return;
  const target = event.target;
  if (target instanceof HTMLElement && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) {
    return;
  }
  const search = document.querySelector('input[type="search"]');
  if (search) {
    event.preventDefault();
    search.focus();
  }
});