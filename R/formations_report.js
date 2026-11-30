(() => {
  'use strict';
  const data = JSON.parse(document.getElementById('formations-data').textContent);
  const $ = id => document.getElementById('formations-' + id);
  const seasons = [...new Set(data.observations.map(r => r.season))].sort((a,b)=>a-b);
  const latest = Math.max(...seasons);
  const latestWeeks = [...new Set(data.observations.filter(r=>r.season===latest&&r.league==='NFL').map(r=>r.week))].sort((a,b)=>a-b);
  let selected = latest;
  const escape = s => String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fmt = n => n == null ? '—' : n.toFixed(2);
  const percent = n => (100*n).toFixed(1)+'%';
  const bar=v=>`<span class="formations-frequency-value"><span class="formations-bar"><i style="width:${Math.min(100,v*100)}%"></i></span><span class="formations-frequency-percent">${percent(v)}</span></span>`;
  function diff(a, b, digits=2, suffix='') {
    if (a == null || b == null) return '—';
    const rounded = Number((a - b).toFixed(digits));
    const color = rounded > 0 ? 'formations-positive' : rounded < 0 ? 'formations-negative' : '';
    return `<span class="${color}">${rounded > 0 ? '+' : ''}${rounded.toFixed(digits)}${suffix}</span>`;
  }
  const order = side => data.positions[side];
  const counts = row => row.counts;
  const extended = mean => [...mean, mean[0]==null?null:mean[0]+mean[1], mean[3]==null?null:mean[3]+mean[4]];
  const displayOrder = side => side==='DEF'?[...order(side),'DL','DB']:order(side);
  const inWindow = row => true;
  const franchisePositions = [...order('OFF'), ...displayOrder('DEF')];
  const sortState = new Map();

  function sortableHeaders(head, columns) {
    for (const [column, label] of Object.entries(columns)) {
      const header = head.rows[0].cells[column];
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'formations-sort';
      button.textContent = label;
      const indicator = document.createElement('span');
      indicator.className = 'formations-sort-indicator';
      indicator.setAttribute('aria-hidden', 'true');
      indicator.textContent = '↕';
      button.append(indicator);
      header.replaceChildren(button);
      button.addEventListener('click', () => {
        const previous = sortState.get(head);
        const direction = previous?.column === column ? -previous.direction : -1;
        sortState.set(head, {column, direction});
        const active = head.querySelector('[aria-sort]');
        if (active) {
          active.removeAttribute('aria-sort');
          active.querySelector('.formations-sort-indicator').textContent = '↕';
        }
        header.setAttribute('aria-sort', direction === -1 ? 'descending' : 'ascending');
        indicator.textContent = direction === -1 ? '↓' : '↑';
        render();
      });
    }
  }

  function sortRows(head, rows) {
    const state = sortState.get(head);
    if (!state) return rows;
    return rows.sort((left, right) => {
      const a = left.values[state.column], b = right.values[state.column];
      if (a == null) return b == null ? 0 : 1;
      if (b == null) return -1;
      return Math.abs(a - b) < 1e-12 ? 0 : state.direction * (a - b);
    });
  }

  function renderFrequency(id, nfl, adl, hasNfl, hasAdl) {
    const body = $(id);
    const rows = [...new Set([...nfl.keys(), ...adl.keys()])].map(label => {
      const nf = nfl.get(label) || 0, ad = adl.get(label) || 0;
      return {label, nf, ad, values: [null, nf, ad, ad - nf]};
    });
    rows.sort((a, b) => Math.max(b.nf, b.ad) - Math.max(a.nf, a.ad));
    body.innerHTML = sortRows(body.closest('table').tHead, rows).map(({label, nf, ad}) =>
      `<tr><th scope="row">${label}</th><td>${bar(nf)}</td><td>${bar(ad)}</td><td>${diff(100*ad,100*nf,1,' pp')}</td></tr>`
    ).join('') + `<tr class="formations-total"><th scope="row">Total</th><td>${hasNfl?'100.0%':'—'}</td><td>${hasAdl?'100.0%':'—'}</td><td></td></tr>`;
  }

  for (const id of ['off-frequency', 'def-frequency', 'def-groups-frequency']) {
    sortableHeaders($(id).closest('table').tHead, {1: 'NFL', 2: 'ADL', 3: 'Gap'});
  }
  const franchiseHead = $('franchise-head');
  franchiseHead.innerHTML = '<tr><th scope="col">Franchise</th><th scope="col">OFF / DEF<br>lineups</th>' +
    franchisePositions.map(p => `<th scope="col">${p}</th>`).join('') + '</tr>';
  sortableHeaders(franchiseHead, Object.fromEntries(franchisePositions.map((p, i) => [i + 2, p])));

  function summarize(season,league,side,team) {
    const rows=data.observations.filter(r=>r.season===season&&r.league===league&&r.side===side&&inWindow(r)&&(!team||r.team===team));
    const teams=new Map();
    for(const r of rows){if(!teams.has(r.team))teams.set(r.team,[]);teams.get(r.team).push(r);}
    const mean=Array(order(side).length).fill(0), frequencies=new Map();
    for(const group of teams.values()) {
      const denominator=group.reduce((s,r)=>s+r.weight,0);
      for(const r of group){const c=counts(r),weight=r.weight/denominator/teams.size,key=side==='OFF'?`${c[1]}${c[3]}${c[0]===1?'':` (${c[0]} QB)`}`:c.join(' / ');c.forEach((v,i)=>mean[i]+=v*weight);frequencies.set(key,(frequencies.get(key)||0)+weight);}
    }
    return {mean:teams.size?mean:mean.map(()=>null),frequencies,teams:teams.size,games:Math.round(rows.reduce((s,r)=>s+r.weight,0))};
  }
  function renderSide(side) {
    const id=side.toLowerCase(),n=summarize(selected,'NFL',side),a=summarize(selected,'ADL',side);
    const excluded=data.coverage.filter(r=>r.season===selected&&r.league==='ADL'&&r.side===side&&inWindow(r)&&!r.included).length;
    $(id+'-sample').textContent=`NFL: ${n.games} team-games · ADL: ${a.games} complete lineups · ${excluded} incomplete or missing`;
    const nm=side==='DEF'?extended(n.mean):n.mean, am=side==='DEF'?extended(a.mean):a.mean;
    const nflTotal = n.mean.every(Number.isFinite) ? n.mean.reduce((sum, value) => sum + value, 0) : null;
    const adlTotal = a.mean.every(Number.isFinite) ? a.mean.reduce((sum, value) => sum + value, 0) : null;
    // Use the base positions to avoid counting the same starters again in DL and DB.
    const error = nflTotal == null || adlTotal == null
      ? null
      : n.mean.reduce((sum, value, i) => sum + Math.abs(a.mean[i] - value), 0) / n.mean.length;
    const tooltipId = `formations-${id}-average-error`;
    $(id+'-means').innerHTML = displayOrder(side).map((p,i) =>
      `<tr><th scope="row">${p}</th><td>${fmt(nm[i])}</td><td>${fmt(am[i])}</td><td>${diff(am[i],nm[i])}</td></tr>`
    ).join('') + `<tr class="formations-total"><th scope="row">Total</th><td>${fmt(nflTotal)}</td><td>${fmt(adlTotal)}</td>
      <td><span class="formations-average-error" tabindex="0" aria-describedby="${tooltipId}">${fmt(error)}<small>Avg. abs. error</small>
      <span class="formations-error-tooltip" id="${tooltipId}" role="tooltip">Average absolute error is the mean size of the ADL–NFL starter gaps across ${order(side).join(', ')}.</span></span></td></tr>`;
    renderFrequency(id+'-frequency', n.frequencies, a.frequencies, n.teams, a.teams);
  }
  function renderDefenseGroups() {
    const groupFrequencies = league => {
      const summary=summarize(selected,league,'DEF'), groups=new Map();
      for(const [key,weight] of summary.frequencies){const c=key.split(' / ').map(Number),group=[c[0]+c[1],c[2],c[3]+c[4]].join(' / ');groups.set(group,(groups.get(group)||0)+weight);}
      return groups;
    };
    const n=groupFrequencies('NFL'),a=groupFrequencies('ADL');
    renderFrequency('def-groups-frequency', n, a, n.size, a.size);
  }
  function render() {
    [...$('years').querySelectorAll('button')].forEach(b=>b.setAttribute('aria-selected',Number(b.dataset.season)===selected?'true':'false'));
    const weeks=[...new Set(data.observations.filter(r=>r.season===selected&&inWindow(r)).map(r=>r.week))].sort((a,b)=>a-b);
    $('context').textContent=`League averages · ${selected}${selected===latest?' season-to-date':''} · weeks ${weeks[0]}–${weeks[weeks.length-1]}`;
    $('def-order').textContent='Order: '+order('DEF').join(' / ');
    renderSide('OFF');renderSide('DEF');renderDefenseGroups();
    $('trend-head').innerHTML='<tr><th>Season</th><th>Weeks</th>'+franchisePositions.map(p=>`<th>${p}</th>`).join('')+'</tr>';
    $('trends').innerHTML=seasons.map(year=>{
      const nf=[...summarize(year,'NFL','OFF').mean,...extended(summarize(year,'NFL','DEF').mean)],ad=[...summarize(year,'ADL','OFF').mean,...extended(summarize(year,'ADL','DEF').mean)];
      const w=[...new Set(data.observations.filter(r=>r.season===year&&inWindow(r)).map(r=>r.week))].sort((a,b)=>a-b);
      return `<tr class="${year===selected?'current':''}"><th scope="row">${year}${year===latest?' YTD':''}</th><td>${w[0]}–${w[w.length-1]}</td>${nf.map((v,i)=>`<td>${fmt(v)} / ${fmt(ad[i])}<span class="formations-trend-gap">${v==null||ad[i]==null?'—':`(${diff(ad[i],v)})`}</span></td>`).join('')}</tr>`;
    }).join('');
    $('trend-note').textContent=`Historical seasons use weeks 1–17. ${latest} covers weeks ${latestWeeks[0]}–${latestWeeks[latestWeeks.length-1]}.`;
    const franchises=[...new Set(data.coverage.filter(r=>r.season===selected&&r.league==='ADL').map(r=>r.team))].sort();
    const franchiseRows = franchises.map(team => {
      const o = summarize(selected, 'ADL', 'OFF', team), d = summarize(selected, 'ADL', 'DEF', team);
      return {team, games: `${o.games} / ${d.games}`, values: [null, null, ...o.mean, ...extended(d.mean)]};
    });
    const summary = franchisePositions.map((_, i) => {
      const values = franchiseRows.map(row => row.values[i + 2]).filter(Number.isFinite).sort((a, b) => a - b);
      if (!values.length) return {};
      const middle = (values.length - 1) / 2;
      return {
        Min: values[0],
        Median: (values[Math.floor(middle)] + values[Math.ceil(middle)]) / 2,
        Mean: values.reduce((sum, value) => sum + value, 0) / values.length,
        Max: values[values.length - 1],
      };
    });
    $('franchises').innerHTML = sortRows(franchiseHead, franchiseRows).map(({team, games, values}) =>
      `<tr><th scope="row">${escape(team)}</th><td>${games}</td>${values.slice(2).map(v=>`<td>${fmt(v)}</td>`).join('')}</tr>`
    ).join('');
    $('franchise-summary').innerHTML = ['Min','Median','Mean','Max'].map(label =>
      `<tr class="formations-total"><th scope="row">${label}</th><td></td>${summary.map(stats => `<td>${fmt(stats[label])}</td>`).join('')}</tr>`
    ).join('');
    const coverage=data.coverage.filter(r=>r.season===selected&&inWindow(r));
    const ties=coverage.filter(r=>r.league==='NFL'&&r.boundary_tie).length;
    $('coverage').textContent=`${selected}: ${coverage.filter(r=>r.league==='NFL').length} NFL team-game sides, with ${ties} tied cutoffs. ADL: ${coverage.filter(r=>r.league==='ADL'&&r.included).length} complete team-week sides; ${coverage.filter(r=>r.league==='ADL'&&!r.included).length} incomplete or missing sides excluded. A side means offense or defense, checked separately.`;
  }
  $('years').innerHTML=seasons.map(year=>`<button type="button" role="tab" aria-controls="formations-report" aria-selected="${year===selected}" data-season="${year}">${year}${year===latest?' · YTD':''}</button>`).join('');
  $('years').addEventListener('click',event=>{const b=event.target.closest('button');if(b){selected=Number(b.dataset.season);render();}});
  $('provenance').textContent='Frozen source captured '+data.manifest.captured_at_utc+'.';
  function selectTab(){const formations=location.hash.startsWith('#formations');document.getElementById('formations-report').hidden=!formations;document.getElementById('roster-composition').hidden=formations;document.querySelectorAll('[aria-label="NFL Realism Report tabs"] a').forEach(a=>{if((a.hash==='#formations-report')===formations)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});}
  window.addEventListener('hashchange',selectTab);selectTab();render();
})();
