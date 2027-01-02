// Expand only the mounted WeChat preview. Clipboard renderers use the original GIF.
function mountPreviewVideos(root, videos) {
  for (const image of root.querySelectorAll('p[data-source-line] > img:only-child')) {
    const block = image.parentElement;
    const source = videos[image.getAttribute('src')];
    if (!source || block.textContent.trim()) continue;

    block.removeAttribute('data-preview-editable');
    block.contentEditable = 'false';
    const player = document.createElement('video');
    player.controls = true;
    player.playsInline = true;
    player.preload = 'metadata';
    player.poster = image.getAttribute('src');
    player.setAttribute('aria-label', image.alt || '视频');
    player.style.width = '100%';
    // Keep player controls out of paste positioning, caret sync and blur re-rendering.
    for (const event of ['pointerdown', 'click', 'focusout']) {
      player.addEventListener(event, e => e.stopPropagation());
    }
    player.addEventListener('play', () => {
      for (const other of root.querySelectorAll('video')) {
        if (other !== player) other.pause();
      }
    });
    player.addEventListener('error', () => player.replaceWith(image), {once: true});
    image.replaceWith(player);
    player.src = source;
  }
}
