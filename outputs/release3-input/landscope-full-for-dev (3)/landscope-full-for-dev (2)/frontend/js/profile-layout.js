(() => {
  const section = document.getElementById('subscription');
  if (!section) return;
  const period = section.querySelector('.subscription-period');
  const toggle = document.createElement('fieldset');
  toggle.className = 'access-toggle';
  toggle.innerHTML = '<legend>Способ доступа</legend><label><input type="radio" name="access-mode" value="single"><span>Разовый доступ</span></label><label><input type="radio" name="access-mode" value="subscription" checked><span>Подписка</span></label>';
  period.before(toggle);
  const recurring = [...section.querySelectorAll('.subscription-period,.subscription-plans,.subscription-summary')];
  const single = section.querySelector('.demo-offer');
  const update = () => {
    const subscription = toggle.querySelector(':checked').value === 'subscription';
    recurring.forEach(el => { el.hidden = !subscription; });
    single.hidden = subscription;
  };
  toggle.addEventListener('change', update);
  update();
  const heading = section.querySelector('h2');
  heading.textContent = 'Доступ к сервису';
  const description = section.querySelector('.profile-muted');
  description.textContent = 'Выберите разовую выгрузку или подписку для регулярной работы.';
  const members = document.getElementById('org-members-list');
  const decorate = () => members.querySelectorAll('.team-member-row:not([data-decorated])').forEach(row => {
    row.dataset.decorated = 'true';
    const avatar = document.createElement('span');
    avatar.className = 'member-avatar';
    avatar.setAttribute('aria-hidden', 'true');
    avatar.textContent = (row.querySelector('strong')?.textContent || '?').trim().slice(0,1).toUpperCase();
    row.prepend(avatar);
  });
  new MutationObserver(decorate).observe(members, {childList:true});
  decorate();
})();
