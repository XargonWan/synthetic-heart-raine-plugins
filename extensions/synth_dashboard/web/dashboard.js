/*
 * dashboard.js - the Dashboard's Extensions view: a card for every installed extension, with what it measures.
 *
 * The page asks one place: its own extension (./api/overview, a relative URL under
 * /x/<id>/). That extension reads the Core through the gateway; this script never
 * calls the Core's /api. What it draws follows what is installed: an extension that
 * is installed gets a card, one that is removed loses it, and each card shows the
 * statistics that extension publishes (nothing, if it publishes none).
 *
 * Everything from the server is put on the page with textContent, never as HTML.
 */
(function () {
    'use strict';

    var REFRESH_MS = 10000;
    var grid = document.getElementById('grid');
    var period = document.getElementById('period');
    var refresh = document.getElementById('refresh');
    var sub = document.getElementById('sub');
    var busy = false;

    function el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) { node.className = className; }
        if (text !== undefined) { node.textContent = text; }
        return node;
    }

    function seconds(value) {
        if (value >= 1) { return value.toFixed(2) + ' s'; }
        return Math.round(value * 1000) + ' ms';
    }

    function number(value) {
        return Number.isInteger(value) ? String(value) : String(Math.round(value * 100) / 100);
    }

    // Rows of one extension's (or the Core's) statistics: [name, text].
    function rowsOf(stats) {
        var rows = [];
        Object.keys(stats.counters || {}).sort().forEach(function (name) {
            rows.push([name, String(stats.counters[name])]);
        });
        Object.keys(stats.gauges || {}).sort().forEach(function (name) {
            rows.push([name, number(stats.gauges[name])]);
        });
        Object.keys(stats.timings || {}).sort().forEach(function (name) {
            var t = stats.timings[name] || {};
            rows.push([name, (t.count || 0) + ' × ' + seconds(t.p50 || 0) + ' (p95 ' + seconds(t.p95 || 0) + ')']);
        });
        return rows;
    }

    // One line per statistic, each laid out on its own: a long value (a timing) must not take the
    // width of the names above it. "name{label=value}" shows the labels under the name.
    function table(rows) {
        var list = el('div', 'rows');
        rows.forEach(function (row) {
            var line = el('div', 'row');
            var key = el('div', 'k');
            var open = row[0].indexOf('{');
            key.appendChild(el('span', 'name', open > 0 ? row[0].slice(0, open) : row[0]));
            if (open > 0) { key.appendChild(el('span', 'labels', row[0].slice(open + 1).replace(/\}$/, ''))); }
            line.appendChild(key);
            line.appendChild(el('div', 'n', row[1]));
            list.appendChild(line);
        });
        return list;
    }

    function statsBlock(stats) {
        var rows = rowsOf(stats);
        return rows.length ? table(rows) : el('div', 'none', 'Publishes no statistics.');
    }

    function card(title, version, state, stateClass, body, extras) {
        var node = el('section', 'card' + (stateClass === 'off' ? ' off' : ''));
        var head = el('header');
        head.appendChild(el('h2', '', title));
        if (version) { head.appendChild(el('span', 'ver', version)); }
        if (state) { head.appendChild(el('span', 'state ' + stateClass, state)); }
        node.appendChild(head);
        (extras || []).forEach(function (extra) { node.appendChild(extra); });
        node.appendChild(body);
        return node;
    }

    function extensionCard(x) {
        var state = x.running ? 'running' : x.enabled ? 'stopped' : 'off';
        var extras = [];
        if (x.description) { extras.push(el('div', 'desc', x.description)); }
        if (x.provides && x.provides.length) {
            var chips = el('div', 'chips');
            x.provides.forEach(function (what) { chips.appendChild(el('span', 'chip', what)); });
            extras.push(chips);
        }
        return card(x.name, x.version, state, state, statsBlock(x.stats), extras);
    }

    function draw(data) {
        grid.textContent = '';
        grid.appendChild(card('SyntH', '', '', '', statsBlock(data.core)));
        data.extensions.forEach(function (x) { grid.appendChild(extensionCard(x)); });
        sub.textContent = data.extensions.length + (data.extensions.length === 1 ? ' extension' : ' extensions')
            + ' installed · ' + (data.days === 1 ? 'today' : 'last ' + data.days + ' days');
    }

    function load() {
        if (busy) { return; }
        busy = true;
        refresh.disabled = true;
        fetch('./api/overview?days=' + encodeURIComponent(period.value), { headers: { 'Accept': 'application/json' } })
            .then(function (resp) {
                if (!resp.ok) { throw new Error('HTTP ' + resp.status); }
                return resp.json();
            })
            .then(draw)
            .catch(function (e) {
                grid.textContent = '';
                grid.appendChild(el('div', 'err', 'The overview could not be read (' + e.message + ').'));
            })
            .then(function () { busy = false; refresh.disabled = false; });
    }

    // The two views of the Dashboard: the Control Deck (control_deck.js) and this one.
    var view = document.getElementById('dash-view');
    var deck = document.getElementById('deck-view');
    var panel = document.getElementById('ext-view');
    var title = document.getElementById('dash-title');
    var subtitle = document.getElementById('dash-subtitle');
    var deckOnly = [document.getElementById('dash-search'), document.querySelector('.dash-advanced-toggle')];
    var showing = false;

    function show(extensions) {
        showing = extensions;
        deck.hidden = extensions;
        panel.hidden = !extensions;
        deckOnly.forEach(function (node) { if (node) { node.hidden = extensions; } });
        view.textContent = extensions ? 'Control Deck' : 'Extensions';
        title.textContent = extensions ? 'Extensions' : 'Control Deck';
        subtitle.textContent = extensions
            ? 'What is installed on this SyntH, and what each extension measures.'
            : 'Knobs, dials & toggles for every adjustable value on this SyntH.';
        if (extensions) { load(); }
    }

    view.addEventListener('click', function () { show(!showing); });
    period.addEventListener('change', load);
    refresh.addEventListener('click', load);
    document.getElementById('dash-refresh').addEventListener('click', function () { if (showing) { load(); } });
    setInterval(function () { if (showing && !document.hidden) { load(); } }, REFRESH_MS);
})();
