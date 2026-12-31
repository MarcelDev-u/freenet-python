const $ = id => document.getElementById(id);
const wide = matchMedia('(min-width: 761px)');
const fitMenu = () => { $('menu').open = wide.matches; };
wide.addEventListener('change', fitMenu);

function route() {
  // Older links use #doc-guide#section.
  const id = location.hash.slice(1).replace(/^doc-([\w-]+)#/, '$1-');
  const target = $(id);
  const doc = target?.closest('article');
  $('home').hidden = !!doc;
  $('library').hidden = !doc;
  if (doc) {
    document.querySelectorAll('article').forEach(el => el.hidden = el !== doc);
    document.querySelectorAll('#list a').forEach(el => el.classList.toggle('active', el.hash === '#' + doc.id));
    fitMenu();
  }
  if (!target) return;
  if (target === doc || id === 'home') window.scrollTo(0, 0);
  else target.scrollIntoView();
  target.tabIndex = -1;
  target.focus({ preventScroll: true });
}
window.addEventListener('hashchange', route);
route();

$('find').oninput = e => {
  const query = e.target.value.trim().toLowerCase();
  let matches = 0;
  for (const group of document.querySelectorAll('#list section')) {
    let shown = 0;
    for (const a of group.querySelectorAll('a')) {
      a.hidden = !a.textContent.toLowerCase().includes(query);
      if (!a.hidden) shown++;
    }
    group.hidden = !shown;
    matches += shown;
  }
  $('empty').textContent = matches ? '' : 'No matches';
};
for (const button of document.querySelectorAll('[data-copy]')) {
  button.onclick = async () => {
    const node = $(button.dataset.copy);
    const label = button.textContent;
    try {
      await navigator.clipboard.writeText(node.textContent);
      button.textContent = 'Copied';
    } catch {
      const range = document.createRange();
      range.selectNodeContents(node);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      button.textContent = document.execCommand('copy') ? 'Copied' : 'Selected';
    }
    button.disabled = true;
    setTimeout(() => {
      button.textContent = label;
      button.disabled = false;
    }, 1600);
  };
}
