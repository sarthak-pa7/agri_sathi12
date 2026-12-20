// Small helpers shared by pages
document.addEventListener("DOMContentLoaded", () => {
  // register page: show only the fields for the chosen role
  const roleInputs = document.querySelectorAll('input[name="role"]');
  const sync = () => {
    const chosen = document.querySelector('input[name="role"]:checked');
    document.querySelectorAll(".only").forEach(el => el.classList.toggle("show", !!chosen && el.dataset.role.split(" ").includes(chosen.value)));
  };
  roleInputs.forEach(r => r.addEventListener("change", sync)); sync();

  // "use my location" buttons fill the lat/lng boxes
  document.querySelectorAll("[data-locate]").forEach(btn => btn.addEventListener("click", () => {
    if (!navigator.geolocation) { alert("This browser cannot share location. Type the latitude and longitude instead."); return; }
    btn.textContent = "Finding location...";
    navigator.geolocation.getCurrentPosition(p => {
      document.querySelectorAll('input[name="lat"]').forEach(i => i.value = p.coords.latitude.toFixed(6));
      document.querySelectorAll('input[name="lng"]').forEach(i => i.value = p.coords.longitude.toFixed(6));
      btn.textContent = "Location filled in";
    }, () => { btn.textContent = "Could not get location. Type it in."; });
  }));
});
