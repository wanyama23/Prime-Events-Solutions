
  // (function(){
  //   const header = document.querySelector('.site-header');
  //   const hero = document.querySelector('.hero');
  //   const threshold = 80; // px scrolled before header becomes solid

  //   function onScroll(){
  //     const scrolled = window.scrollY || window.pageYOffset;
  //     if (scrolled > threshold) {
  //       header.classList.add('solid');
  //     } else {
  //       header.classList.remove('solid');
  //     }
  //   }

  //   // Run on load and scroll
  //   window.addEventListener('scroll', onScroll, { passive: true });
  //   document.addEventListener('DOMContentLoaded', onScroll);

  //   // Optional: toggle palette via data attribute (for quick preview)
  //   window.setPalette = function(name){
  //     document.body.classList.remove('palette-default','palette-navy','palette-green');
  //     document.body.classList.add(name || 'palette-default');
  //   };
  // })();

  // setPalette('palette-green')   // deep green + gold
  // setPalette('palette-default') // warm gold

(function () {
  // Use the actual navbar id used in the template
  const header = document.getElementById('mainNavbar');
  const threshold = 80; // px scrolled before header becomes solid

  function onScroll() {
    const scrolled = window.scrollY || window.pageYOffset;
    if (!header) return;
    if (scrolled > threshold) header.classList.add('solid');
    else header.classList.remove('solid');
  }

  // Palette helper: add one palette class at a time
  window.setPalette = function (name) {
    document.body.classList.remove('palette-default', 'palette-navy', 'palette-green');
    if (name) document.body.classList.add(name);
  };

  // Run after DOM is ready
  document.addEventListener('DOMContentLoaded', function () {
    // Ensure header state is correct on load
    onScroll();

    // Example: set the default palette once (choose one)
    // setPalette('palette-green');   // deep green + gold
    // setPalette('palette-navy');    // navy + gold
    setPalette('palette-default');   // warm gold (change as needed)

    // Attach scroll listener
    window.addEventListener('scroll', onScroll, { passive: true });
  });
})();


