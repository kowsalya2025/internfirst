// tiny interactions
document.querySelectorAll('.menu-card').forEach(c=>{
  c.addEventListener('click', ()=> c.classList.toggle('selected'));
});
