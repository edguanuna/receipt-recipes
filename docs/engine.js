// Browser port of recipe_engine.py and similarity.py, for the demo. No API calls.
// tests/test_demo_engine.py runs this with node and checks it picks the same recipes as the Python.
// If you change the scoring in Python, change it here too (settings come from demo-data.js).
(function (root) {
  const D = () => root.DEMO;
  const opts = item => item.split('|');
  const MEALS = ['breakfast', 'lunch', 'dinner', 'snack'];

  function scoreRecipe(recipe, bought, pantry, useSoon) {
    const missing = [], used = new Set();
    for (const ing of recipe.ingredients) {
      const hits = opts(ing.item).filter(o => bought.has(o));
      if (hits.length) used.add(hits[0]);
      if (!ing.optional && !opts(ing.item).some(o => bought.has(o) || pantry.has(o)))
        missing.push(ing.item.replace(/\|/g, ' or '));
    }
    const p = recipe.approx_per_serving;
    const uses = [...used].sort(), usesSoon = uses.filter(u => useSoon.has(u));
    const score = uses.length * 10 + usesSoon.length * D().engine.useSoonBonus
      + p.protein_g / Math.max(p.calories, 1) * 20;
    return { recipe, missing, uses, uses_soon: usesSoon, score };
  }

  function match(bought, useSoon) {
    const pantry = new Set(D().staples);
    return D().recipes.map(r => scoreRecipe(r, bought, pantry, useSoon))
      .filter(s => s.uses.length)
      .sort((a, b) => a.missing.length - b.missing.length || b.score - a.score);
  }

  function features(r) {
    const tags = new Set(r.tags || []);
    let meal = MEALS.filter(m => tags.has(m));
    if (!meal.length) meal = ['dinner'];
    let method = [...new Set((r.equipment || []).flatMap(e => e.split('|')))];
    if (!method.length) method = ['no-cook'];
    return {
      style: [r.style || 'unknown'], protein: [r.protein || 'unknown'],
      ingredients: [...new Set(r.ingredients.flatMap(i => i.item.split('|')))], meal, method,
    };
  }

  function similarity(a, b) {
    const fa = features(a), fb = features(b), W = D().engine.weights;
    let total = 0;
    for (const g of Object.keys(W)) {
      const setB = new Set(fb[g]);
      const shared = fa[g].filter(v => setB.has(v)).length;
      if (shared) total += W[g] * shared / Math.sqrt(fa[g].length * fb[g].length);
    }
    return total;
  }

  const isLightMeal = r => !features(r).meal.some(m => m === 'lunch' || m === 'dinner');

  function pickDiverse(candidates, shown, count) {
    if (!candidates.length) return [];
    const E = D().engine;
    const top = Math.max(...candidates.map(s => s.score));
    const pool = candidates.slice(), picks = [];
    while (pool.length && picks.length < count) {
      const earlier = shown.concat(picks.map(p => p.recipe));
      const closest = s => earlier.length ? Math.max(...earlier.map(e => similarity(s.recipe, e))) : 0;
      const value = s => E.qualityVsDifference * (s.score / top) - (1 - E.qualityVsDifference) * closest(s)
        - (isLightMeal(s.recipe) ? E.lightMealPenalty : 0);
      let best = pool[0], bestV = value(best);
      for (const s of pool.slice(1)) { const v = value(s); if (v > bestV + 1e-12) { best = s; bestV = v; } }
      pool.splice(pool.indexOf(best), 1);
      picks.push({ ...best, similarity_to_earlier: earlier.length ? closest(best) : null });
    }
    return picks;
  }

  // writeRecipe(bought, avoidNames, useSoon, mustUse) stands in for Claude in the real app.
  // It returns a recipe-shaped object or null ("couldn't write one").
  function pickRecipes(bought, { shown = [], count = 2, useSoon = new Set(), writeRecipe = () => null } = {}) {
    if (!bought.size) return { recipes: [], rescue: null, one_more: [], message:
      "We didn't find any cooking ingredients on this receipt (it looks like snacks, drinks or household items). " +
      'Try another receipt, or add items by hand.' };
    const exclude = new Set(shown.map(r => r.id));
    const ranked = match(bought, useSoon);
    const makeable = ranked.filter(s => !s.missing.length && !exclude.has(s.recipe.id));
    const picks = pickDiverse(makeable, shown, count);
    const results = picks.map(s => ({ ...s.recipe, uses: s.uses, uses_soon: s.uses_soon, source: 'database' }));
    let aiFailed = false;
    while (results.length < count) {
      const ai = writeRecipe(bought, shown.concat(results).map(r => r.name), useSoon, false);
      if (!ai) { aiFailed = true; break; }
      results.push(ai);
    }
    let rescue = null;
    const usedNow = new Set(results.flatMap(r => r.uses));
    const stranded = new Set([...useSoon].filter(u => !usedNow.has(u)));
    if (stranded.size && !aiFailed) {
      const picked = new Set(results.map(r => r.id));
      const options = makeable.filter(s => !picked.has(s.recipe.id) && s.uses.some(u => stranded.has(u)));
      if (options.length) {
        const n = s => s.uses.filter(u => stranded.has(u)).length;
        let best = options[0];
        for (const s of options.slice(1)) if (n(s) > n(best) || (n(s) === n(best) && s.score > best.score)) best = s;
        rescue = { ...best.recipe, uses: best.uses, uses_soon: best.uses_soon, source: 'database' };
      } else {
        rescue = writeRecipe(bought, shown.concat(results).map(r => r.name), stranded, true);
      }
      if (rescue) {
        rescue.rescues = rescue.uses.filter(u => stranded.has(u)).sort();
        if (!rescue.rescues.length) rescue = null;
      }
    }
    const one_more = ranked.filter(s => s.missing.length === 1 && !exclude.has(s.recipe.id)).slice(0, 3)
      .map(s => ({ id: s.recipe.id, name: s.recipe.name, add: s.missing[0], uses: s.uses }));
    let message = null;
    if (aiFailed && !results.length) message = "We couldn't come up with a recipe right now. Check the 'one more ingredient' ideas.";
    else if (aiFailed) message = "We could only find one recipe right now. Tap 'Something else' for another.";
    else if (!picks.length) message = "Not much here to cook a full meal with, so these are simple ideas. " +
      "Check the 'one more ingredient' suggestions for a bigger meal.";
    return { recipes: results, rescue, one_more, message };
  }

  // Freshness, as in pantry_store.py.
  function status(name, daysAgo) {
    const left = D().shelfLife[name] - daysAgo;
    return { left, status: left < 0 ? 'check' : left <= D().useSoonDays ? 'use_soon' : 'fresh' };
  }

  const Engine = { scoreRecipe, match, similarity, pickDiverse, pickRecipes, status };
  if (typeof module !== 'undefined') module.exports = Engine; else root.Engine = Engine;
})(typeof window !== 'undefined' ? window : globalThis);
