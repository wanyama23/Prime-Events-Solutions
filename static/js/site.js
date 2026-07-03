<script>
document.addEventListener('DOMContentLoaded', function () {
  // subtle parallax on hero background
  const heroBg = document.querySelector('.hero-bg');
  if (heroBg) {
    window.addEventListener('scroll', function () {
      const y = Math.min(window.scrollY / 6, 60);
      heroBg.style.transform = `translateY(${y}px) scale(1.05)`;
    }, { passive: true });
  }

  // newsletter submit handler
  window.newsletterSubmit = function(form){
    const email = form.querySelector('input[type="email"]').value;
    if (!email) return false;
    form.querySelector('button').textContent = 'Sending…';
    return true;
  };

  // add-to-cart visual feedback
  document.querySelectorAll('.add-to-cart').forEach(btn=>{
    btn.addEventListener('click', function(){
      const id = this.dataset.id;
      this.textContent = 'Added';
      this.disabled = true;
      setTimeout(()=>{ this.textContent = 'Add'; this.disabled = false; }, 1200);
      // optionally send AJAX to /cart/add here
    });
  });
});
</script>
