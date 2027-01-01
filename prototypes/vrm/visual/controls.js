import { BoxGeometry, Mesh, MeshBasicMaterial } from 'three';
import { ledgeSpecs } from '../data/ledges.js';

const input = selector => document.querySelector(selector);

export function controls(stage, current) {
  const ledges = new Map();
  const select = input('#ledge');
  const shift = input('#shift');
  for (const spec of ledgeSpecs) {
    const block = new Mesh(new BoxGeometry(spec.width, 0.06, 0.38), new MeshBasicMaterial({ color: 0x6a99ac }));
    block.position.set(spec.x + spec.width / 2, spec.y - 0.03, spec.z - 0.19);
    stage.scene.add(block);
    select.add(new Option(`${spec.id} ledge`, spec.id));
    ledges.set(spec.id, { spec, block, x: spec.x });
  }

  const selected = () => {
    const row = ledges.get(select.value);
    return row && { ...row.spec, x: row.x };
  };
  function pose(op) {
    const active = current();
    const ledge = selected();
    let receipt;
    if (!active?.seat) receipt = { op, status: 'unsupported', reason: active ? 'Leg rig unavailable' : 'No VRM loaded' };
    else if (op === 'sit') receipt = active.seat.sit(ledge, ledge?.width / 2);
    else if (op === 'follow') receipt = active.seat.follow(ledge);
    else receipt = active.seat.release();
    active?.vrm.humanoid.update();
    input('#receipt').textContent = JSON.stringify(receipt, null, 2);
    stage.render();
  }

  input('#sit').onclick = () => pose('sit');
  input('#release').onclick = () => pose('release');
  select.onchange = () => {
    const ledge = selected();
    shift.disabled = !ledge;
    shift.value = ledge ? ledge.x - ledges.get(ledge.id).spec.x : 0;
  };
  shift.oninput = () => {
    const row = ledges.get(select.value);
    if (!row) return;
    row.x = row.spec.x + Number(shift.value);
    row.block.position.x = row.x + row.spec.width / 2;
    pose('follow');
  };
}

export function bindArms(rig, humanoid, render) {
  const field = input('#arms');
  const status = input('#arm-status');
  field.disabled = !rig;
  status.textContent = rig ? 'Arms relaxed.' : 'Arm poses unsupported by this rig.';
  let frame;
  field.onclick = event => {
    const button = event.target.closest('button');
    if (!button || !rig) return;
    const reset = button.value === 'reset';
    if (!reset && !rig.command(button.value)) return;
    cancelAnimationFrame(frame);
    const start = performance.now();
    const instant = reset || matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reset) rig.reset();
    function draw(now) {
      const t = instant ? 1 : Math.min(1, Math.max(0, (now - start) / 650));
      if (!reset && !rig.sample(t)) {
        status.textContent = 'Could not apply arm pose.';
        return;
      }
      humanoid.update();
      render();
      if (t < 1) frame = requestAnimationFrame(draw);
      else status.textContent = `${button.textContent} applied.`;
    }
    draw(start);
  };
  return () => cancelAnimationFrame(frame);
}

export function bindExpressions(manager, render) {
  const names = input('#expression');
  const weight = input('#weight');
  const clear = input('#clear-expressions');
  const status = input('#expression-status');
  names.replaceChildren(new Option('Choose an expression', ''));
  const expressions = manager?.expressions ?? [];
  for (const { expressionName: name } of expressions) names.add(new Option(name, name));
  names.disabled = clear.disabled = !expressions.length;
  weight.disabled = true;
  weight.value = 0;
  status.textContent = expressions.length ? 'No expression weights set.' : 'Expressions unsupported by this rig.';
  names.onchange = () => {
    weight.disabled = !names.value;
    weight.value = manager?.getValue(names.value) ?? 0;
  };
  weight.oninput = () => {
    if (!names.value) return;
    manager.setValue(names.value, Number(weight.value));
    manager.update();
    status.textContent = `${names.value}: ${weight.value}`;
    render();
  };
  clear.onclick = () => {
    manager.resetValues();
    manager.update();
    weight.value = 0;
    status.textContent = 'Expression weights cleared.';
    render();
  };
}