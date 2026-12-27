// POE2DB 名詞爬蟲：在 https://poe2db.tw/tw/ 頁面的瀏覽器 Console 貼上執行。
// 會抓各分類頁的「英文網址 → 繁中名稱」，再抓 /cn/ 同一頁補簡中名稱，最後下載 poe2db_YYYYMMDD.tsv。
// 接著跑：python 開發工具/build_poe2db.py poe2db_YYYYMMDD.tsv
(async () => {
  const NAV = new Set(['', 'Items', 'Gem', 'Modifiers', 'Crafting', 'Quest', 'passive-skill-tree/', 'patreon', 'atlas-skill-tree/']);
  const pages = ['Claws','Daggers','Wands','One_Hand_Swords','One_Hand_Axes','One_Hand_Maces','Sceptres','Spears','Flails','Bows','Staves',
    'Two_Hand_Swords','Two_Hand_Axes','Two_Hand_Maces','Quarterstaves','Crossbows','Traps','Talismans','Quivers','Shields','Tower_Shields','Targes','Crest_Shields','Bucklers','Foci',
    'Gloves','Boots','Body_Armours','Helmets','Amulets','Rings','Belts','Life_Flasks','Mana_Flasks','Charms','Stackable_Currency','Augment',
    'Omen','Incubators','Liquid_Emotions','Essence','Splinter','Catalysts','Waystones','Map_Fragments','Inscribed_Ultimatum','Tablet',
    'Trial_Coins','Pinnacle_Keys','Jewels','Vault_Keys','Relics','Unique_item','Skill_Gems','Support_Gems','Spirit_Gems','Lineage_Supports',
    'Meta_Skill_Gem','Keywords','Desecrated_Modifiers','Reforging_Bench','Ascendancy_class','Character_class','Keystone','Notable',
    'Passive_skill','Act_1','Act_2','Act_3','Act_4','Act_5','Act_6','Interlude','Interlude_Curse_of_Holten','Interlude_The_Stolen_Barya',
    'Interlude_Doryanis_Contingency','EndGame','NPCs','Monster','QuestRewards','Runes_of_Aldur_league','Runes_of_Aldur_items',
    'Runes_of_Aldur_uniques','Runes_of_Aldur_gems','Forbidden_Rites_items','Fate_of_the_Vaal_league','Fate_of_the_Vaal_items','Fate_of_the_Vaal_uniques','Fate_of_the_Vaal_gems','Verisium','Expedition_Logbook','Atziris_Temple','Shrine','Strongbox','Archnemesis',
    'Azmeri_Spirit','Rogue_Exile','Abyss','Breach','Ritual','Delirium','Expedition','The_Burning_Monolith','Trial_of_the_Sekhemas',
    'The_Trial_of_Chaos','Hideout','Duelist','Shadow','Warrior','Ranger','Huntress','Witch','Sorceress','Mercenary','Druid','Monk','Cultivated'];
  const ext = (h, lang) => {
    const d = new DOMParser().parseFromString(h, 'text/html'), out = [];
    d.querySelectorAll('a[href]').forEach(a => {
      let u = a.getAttribute('href');
      if (!u || u[0] === '#' || u.startsWith('http') || u.includes('?')) return;
      u = u.replace(new RegExp('^/' + lang + '/'), '').replace(/#.*/, '');
      const t = a.textContent.trim();
      if (t && /[一-鿿]/.test(t)) out.push([u, t]);
    });
    return out;
  };
  const DB = {};
  const crawl = async (p, lang) => {
    try {
      const r = await fetch('/' + lang + '/' + p);
      if (!r.ok) return;
      for (const [s, t] of ext(await r.text(), lang)) {
        if (NAV.has(s) || s.includes('/') || s === p) continue;
        if (lang === 'tw') { if (!DB[s]) DB[s] = { tw: t, cat: p }; }
        else if (DB[s] && !DB[s].cn) DB[s].cn = t;
      }
    } catch (e) { console.warn(p, e); }
  };
  for (const lang of ['tw', 'cn'])
    for (let i = 0; i < pages.length; i += 4) await Promise.all(pages.slice(i, i + 4).map(p => crawl(p, lang)));
  const txt = Object.entries(DB).map(([k, v]) => [k, v.tw, v.cn || '', v.cat].join('\t')).join('\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['﻿' + txt], { type: 'text/tab-separated-values' }));
  a.download = 'poe2db_' + new Date().toISOString().slice(0, 10).replace(/-/g, '') + '.tsv';
  document.body.appendChild(a); a.click();
  console.log('完成', Object.keys(DB).length, '個名詞');
})();
