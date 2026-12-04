async function checkScrollbar(narrow) {
    const frame = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const assert = (ok, message) => { if (!ok) throw new Error(message); };
    document.querySelector('[data-x="hview"][data-v="proj"]').click();
    await frame();
    const list = document.querySelector('.pv-cols');
    const scroller = document.querySelector('#scroller');
    const bar = document.querySelector('#hbar');
    assert(list && list.querySelectorAll('.tcard').length === 72, 'synthetic project cards did not load');
    assert(list.scrollWidth > list.clientWidth + 100, 'fixture must overflow horizontally');

    if (narrow) {
        assert(getComputedStyle(bar).display === 'none', 'narrow layout should use native scrolling');
        list.scrollLeft = 160;
        assert(list.scrollLeft >= 150, 'native horizontal scrolling no longer works');
        return `narrow layout (${innerWidth}px): native scrolling still works`;
    }

    function verifyNoOverlap() {
        assert(!bar.hidden && getComputedStyle(bar).display !== 'none', 'overflowing cards need the horizontal slider');
        const dock = bar.getBoundingClientRect();
        const vp = scroller.getBoundingClientRect();
        const cards = [...list.querySelectorAll('.tcard')].map(el => el.getBoundingClientRect());
        const overlap = cards.some(r => Math.min(r.right, vp.right, dock.right) - Math.max(r.left, vp.left, dock.left) > 1 &&
            Math.min(r.bottom, vp.bottom, dock.bottom) - Math.max(r.top, vp.top, dock.top) > 1);
        assert(!overlap, `horizontal slider covers a card (slider top ${dock.top}, content bottom ${vp.bottom})`);
        assert(vp.bottom <= dock.top + 1, 'scrollbar should have its own row outside the content viewport');
    }
    verifyNoOverlap();
    list.scrollLeft = 0;
    bar.dispatchEvent(new WheelEvent('wheel', { deltaX: 230, cancelable: true, bubbles: true }));
    await frame();
    assert(list.scrollLeft >= 220, 'slider no longer controls horizontal scrolling');
    scroller.scrollTop = 200;
    await frame();
    verifyNoOverlap();
    const left = list.scrollLeft;
    bar.querySelector('[data-d="1"]').click();
    await new Promise(resolve => setTimeout(resolve, 450));
    assert(list.scrollLeft > left, 'right arrow did not move the cards');
    scroller.scrollTop = scroller.scrollHeight;
    await frame();
    assert(bar.hidden, 'slider should disappear when the overflowing cards leave the viewport');
    return `desktop layout (${innerWidth}px): no card overlap while scrolling; slider and arrow still work`;
}
