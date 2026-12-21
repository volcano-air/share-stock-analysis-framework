(function() {
  var gd = document.getElementsByClassName('plotly-graph-div')[0];
  if (!gd || gd._autoYBound) return;
  gd._autoYBound = true;
  var syncing = false;
  var displayTitle = gd.layout.title && gd.layout.title.text;
  var footerIndex = (gd.layout.annotations || []).findIndex(function(a) { return a.name === 'chart-footer'; });
  var footerText = footerIndex < 0 ? '' : gd.layout.annotations[footerIndex].text;
  var menuTypes = (gd.layout.updatemenus || []).map(function(menu) { return menu.type; });
  var measure = document.createElement('canvas').getContext('2d');
  var fontFamily = (gd.layout.font && gd.layout.font.family) || 'sans-serif';

  function textWidth(text, size, bold) {
    measure.font = (bold ? 'bold ' : '') + size + 'px ' + fontFamily;
    return measure.measureText(text).width;
  }

  function wrapText(html, width, normalSize) {
    var parts = html.match(/<[^>]+>|[a-z0-9_.,:/%+~^()\-]+|\s+|[^\s<>]/gi) || [];
    var styles = [{size: normalSize, bold: false}];
    var line = 0, result = '';
    var pending = '';
    parts.forEach(function(part, index) {
      if (/^<br\s*\/?\s*>$/i.test(part)) {
        result += '<br>';
        line = 0;
        pending = '';
      } else if (part[0] === '<') {
        if (/^<\/(b|span)>/.test(part)) styles.pop();
        if (/^<(b|span)\b/.test(part)) {
          var fontSize = part.match(/font-size:([\d.]+)px/);
          var previous = styles[styles.length - 1];
          styles.push({size: fontSize ? Number(fontSize[1]) : previous.size, bold: previous.bold || /^<b\b/.test(part)});
        }
        result += part;
      } else if (/^\s+$/.test(part)) {
        if (line) pending = part;
      } else {
        var style = styles[styles.length - 1];
        var space = textWidth(pending, style.size, style.bold);
        var word = textWidth(part, style.size, style.bold);
        if (part === '|' && line) {
          var next = [];
          for (var i = index + 1; i < parts.length && parts[i] !== '|' && !/^<br/i.test(parts[i]); i++) {
            if (parts[i][0] !== '<') next.push(parts[i]);
          }
          var group = textWidth(next.join('').trim(), style.size, false);
          if (group < width && line + space + word + group + 6 > width) {
            result += '<br>';
            line = 0;
            pending = '';
            return;
          }
        }
        if (line && line + space + word > width) {
          result += '<br>';
          line = 0;
          pending = '';
          space = 0;
        }
        result += pending + part;
        pending = '';
        line += space + word;
      }
    });
    return result;
  }

  function computePresentation() {
    if (!displayTitle) return null;
    var width = gd.clientWidth;
    if (!width) return null;
    var compact = width < 680;
    var fontSize = compact ? 14 : 17;
    var noteSize = compact ? 13 : 15;
    var tickSize = compact ? 13 : 16.5;
    var btnSize = compact ? 13.5 : 16;
    var axisTitleSize = compact ? 13.5 : 17;
    var left = compact ? 52 : 98;
    var right = compact ? (gd.layout.yaxis2 ? 60 : 20) : 98;
    var plotWidth = Math.max(160, width - left - right);
    var title = displayTitle;
    if (compact) {
      title = title.replace(/font-size:30px/g, 'font-size:21px')
        .replace(/font-size:25px/g, 'font-size:18px')
        .replace(/font-size:22px/g, 'font-size:17px')
        .replace(/font-size:21px/g, 'font-size:16px')
        .replace(/font-size:19px/g, 'font-size:15px');
    }
    title = wrapText(title, plotWidth + right - 24, fontSize);
    var footer = wrapText(footerText, plotWidth + right - 20, noteSize);
    var menus = gd.layout.updatemenus || [];
    var menuRow = 0, menuX = 0;
    var placements = menus.map(function(menu, i) {
      var buttons = menu.buttons || [];
      var widths = buttons.map(function(b) { return textWidth(b.label || '', btnSize, false) + (compact ? 28 : 42); });
      var size = widths.reduce(function(a, b) { return a + b; }, 0);
      var type = menuTypes[i];
      if (type === 'dropdown' || size > plotWidth - 4) {
        type = 'dropdown';
        size = Math.max.apply(null, widths.concat([0])) + 20;
      }
      if (menuX && menuX + size > plotWidth) { menuRow++; menuX = 0; }
      var placement = {row: menuRow, x: menuX / plotWidth, xanchor: 'left', size: size, type: type};
      menuX += size + 12;
      return placement;
    });
    if (!compact && menuRow === 0 && placements.length > 1) {
      var rightX = 1.0;
      for (var j = placements.length - 1; j >= 1; j--) {
        placements[j].x = rightX;
        placements[j].xanchor = 'right';
        rightX -= (placements[j].size + 14) / plotWidth;
      }
    }

    var legends = (gd.data || []).concat(gd.layout.shapes || []).filter(function(item) {
      return item.name && item.visible !== false && (item.showlegend === true || (item.type !== 'rect' && item.type !== 'line' && item.showlegend !== false));
    });
    var legendPad = compact ? 60 : 76;
    var legendRows = 0, legendX = 0;
    if (gd.layout.showlegend !== false && (legends.length > 1 || gd.layout.showlegend === true)) {
      legendRows = 1;
      legends.forEach(function(item) {
        var span = Math.max(textWidth(item.name, fontSize, false) + legendPad, item.legendwidth ? (item.legendwidth + 10) : 0);
        if (legendX && legendX + span > plotWidth - 20) { legendRows++; legendX = 0; }
        legendX += span;
      });
    }

    var menuRows = menus.length ? menuRow + 1 : 0;
    var legendRowH = 32;
    var legendBottom = 48 + menuRows * 44;
    var gapLines = (title.match(/font-size:12px/g) || []).length;
    var textLines = Math.max(1, title.split('<br>').length - gapLines);
    var topPad = compact ? 26 : 38;
    var top = topPad + textLines * (compact ? 25 : 31) + gapLines * 14 + legendBottom + legendRows * legendRowH;
    var bottom = (compact ? 44 : 50) + (footer ? footer.split('<br>').length * (compact ? 20 : 22) : 0);
    var viewH = Math.max(420, Math.round((window.innerHeight || 720) * 0.96));
    var minPlotH = compact ? 250 : Math.min(440, Math.max(260, viewH - top - bottom));
    var height = Math.max(viewH, top + bottom + minPlotH);
    var plotHeight = height - top - bottom;
    gd.style.height = height + 'px';
    var patch = {
      'title.text': title, 'title.x': 0.5, 'title.xanchor': 'center', 'title.y': 1 - (compact ? 26 : 36) / height, 'title.yanchor': 'top',
      'height': height, 'margin.l': left, 'margin.r': right, 'margin.t': top, 'margin.b': bottom,
      'legend.font.size': fontSize, 'legend.x': 0.5, 'legend.xanchor': 'center',
      'legend.y': 1 + (legendBottom + legendRows * legendRowH) / plotHeight,
      'xaxis.tickfont.size': tickSize, 'xaxis.nticks': compact ? 5 : null,
      'yaxis.tickfont.size': tickSize, 'yaxis.nticks': compact ? 6 : null
    };
    if (gd.layout.yaxis2) {
      patch['yaxis2.tickfont.size'] = tickSize;
      patch['yaxis2.nticks'] = compact ? 6 : null;
    }
    (gd.layout.annotations || []).forEach(function(ann, idx) {
      if (ann && ann.xref === 'paper' && ann.y >= 1 && ann.font) {
        patch['annotations[' + idx + '].font.size'] = axisTitleSize;
        if (ann.x === 0) patch['annotations[' + idx + '].xanchor'] = 'left';
        if (ann.x === 1) patch['annotations[' + idx + '].xanchor'] = 'right';
      }
    });
    placements.forEach(function(item, i) {
      var menu = 'updatemenus[' + i + ']';
      patch[menu + '.x'] = item.x;
      patch[menu + '.y'] = 1 + (40 + (menuRows - 1 - item.row) * 44) / plotHeight;
      patch[menu + '.type'] = item.type;
      patch[menu + '.font.size'] = btnSize;
      patch[menu + '.xanchor'] = item.xanchor;
    });
    if (footerIndex >= 0) {
      var foot = 'annotations[' + footerIndex + ']';
      patch[foot + '.text'] = footer;
      patch[foot + '.y'] = -(compact ? 40 : 42) / plotHeight;
      patch[foot + '.font.size'] = noteSize;
    }
    return {
      patch: patch,
      plotWidth: plotWidth,
      plotHeight: plotHeight
    };
  }
  function presentationUpdates() {
    var info = computePresentation();
    return info ? info.patch : {};
  }
  function segHitsBox(x1, y1, x2, y2, bx1, by1, bx2, by2) {
    if (Math.max(x1, x2) < bx1 || Math.min(x1, x2) > bx2 || Math.max(y1, y2) < by1 || Math.min(y1, y2) > by2) return false;
    var dx = x2 - x1, dy = y2 - y1, t0 = 0, t1 = 1;
    var p = [-dx, dx, -dy, dy];
    var q = [x1 - bx1, bx2 - x1, y1 - by1, by2 - y1];
    for (var k = 0; k < 4; k++) {
      if (p[k] === 0) {
        if (q[k] < 0) return false;
      } else {
        var t = q[k] / p[k];
        if (p[k] < 0) { if (t > t1) return false; if (t > t0) t0 = t; }
        else { if (t < t0) return false; if (t < t1) t1 = t; }
      }
    }
    return t0 <= t1;
  }
  function boxesOverlap(ax1, ay1, ax2, ay2, bx1, by1, bx2, by2) {
    return !(ax2 < bx1 || ax1 > bx2 || ay2 < by1 || ay1 > by2);
  }
  function placeNonOverlappingAnnotations(upd, presInfo) {
    if (!presInfo || !presInfo.plotWidth || !presInfo.plotHeight) return;
    var anns = gd.layout && gd.layout.annotations;
    if (!anns || !anns.length) return;
    var plotW = presInfo.plotWidth;
    var plotH = presInfo.plotHeight;
    var compact = (gd.clientWidth || 1000) < 680;
    var xr = upd['xaxis.range'] || (gd.layout.xaxis && !gd.layout.xaxis.autorange && gd.layout.xaxis.range) || [dataMinMs, dataMaxMs];
    var x0 = parseDay(xr[0]), x1 = parseDay(xr[1]);
    if (!isFinite(x0) || !isFinite(x1) || x1 <= x0) return;

    function getAxisMeta(yref) {
      var axKey = (yref && yref !== 'y') ? ('yaxis' + String(yref).slice(1)) : 'yaxis';
      var axObj = (gd.layout && gd.layout[axKey]) || {};
      var isLog = (upd[axKey + '.type'] || axObj.type) === 'log';
      var rng = upd[axKey + '.range'] || axObj.range || initialRanges[axKey];
      if (!rng || rng.length < 2) return null;
      return {isLog: isLog, r0: Number(rng[0]), r1: Number(rng[1])};
    }
    function toPy(val, yref) {
      var m = getAxisMeta(yref);
      if (!m || !isFinite(val) || m.r1 <= m.r0) return NaN;
      var v = m.isLog ? (val > 0 ? Math.log10(val) : NaN) : val;
      if (!isFinite(v)) return NaN;
      return (1 - (v - m.r0) / (m.r1 - m.r0)) * plotH;
    }

    var segments = [];
    var barBoxes = [];
    (gd.data || []).forEach(function(tr) {
      if (!tr || !tr.x || tr.visible === false || tr.visible === 'legendonly') return;
      var ys = getTraceY(tr);
      if (!ys.length) return;
      var yref = tr.yaxis || 'y';
      if (tr.type === 'bar') {
        var zeroPy = toPy(0, yref);
        if (!isFinite(zeroPy)) zeroPy = plotH;
        var barHalf = Math.max(3, typeof tr.width === 'number' ? (tr.width / (x1 - x0) * plotW * 0.5) : (plotW / Math.max(20, tr.x.length * 2)));
        for (var bi = 0; bi < tr.x.length; bi++) {
          var bms = parseDay(tr.x[bi]);
          var bv = toFiniteNum(ys[bi]);
          if (!isFinite(bms) || !isFinite(bv)) continue;
          var bpx = (bms - x0) / (x1 - x0) * plotW;
          if (bpx + barHalf < -10 || bpx - barHalf > plotW + 10) continue;
          var bpy = toPy(bv, yref);
          if (isFinite(bpy)) barBoxes.push([bpx - barHalf, Math.min(bpy, zeroPy), bpx + barHalf, Math.max(bpy, zeroPy)]);
        }
        return;
      }
      var prevPx = NaN, prevPy = NaN;
      for (var si = 0; si < tr.x.length; si++) {
        var sms = parseDay(tr.x[si]);
        var sv = toFiniteNum(ys[si]);
        if (!isFinite(sms) || !isFinite(sv)) {
          if (tr.connectgaps === false) { prevPx = NaN; prevPy = NaN; }
          continue;
        }
        var spx = (sms - x0) / (x1 - x0) * plotW;
        var spy = toPy(sv, yref);
        if (!isFinite(spy)) { prevPx = NaN; prevPy = NaN; continue; }
        if (isFinite(prevPx) && !(Math.max(prevPx, spx) < -20 || Math.min(prevPx, spx) > plotW + 20)) {
          segments.push([prevPx, prevPy, spx, spy]);
        }
        prevPx = spx; prevPy = spy;
      }
    });

    var meta = gd.layout && gd.layout.meta;
    var hasQuantileAnns = Boolean(meta && meta.has_quantile_band && anns.length >= 3);
    var hLines = [];
    if (hasQuantileAnns) {
      for (var ha = 0; ha < 3; ha++) {
        if (upd['annotations[' + ha + '].visible'] === false) continue;
        var hVal = ('annotations[' + ha + '].y' in upd) ? upd['annotations[' + ha + '].y'] : anns[ha].y;
        var hPy = toPy(toFiniteNum(hVal), anns[ha].yref || 'y');
        if (isFinite(hPy)) hLines.push(hPy);
      }
    }

    var placedBoxes = [];
    function scoreBox(rx1, ry1, rx2, ry2, ignoreLinePy) {
      var penalty = 0;
      if (rx1 < 2 || rx2 > plotW - 2 || ry1 < 2 || ry2 > plotH - 2) penalty += 1e6;
      for (var pi = 0; pi < placedBoxes.length; pi++) {
        var pb = placedBoxes[pi];
        if (boxesOverlap(rx1 - 4, ry1 - 3, rx2 + 4, ry2 + 3, pb[0], pb[1], pb[2], pb[3])) penalty += 1e4;
      }
      var hx1 = rx1 - 4, hy1 = ry1 - 4, hx2 = rx2 + 4, hy2 = ry2 + 4;
      for (var si = 0; si < segments.length; si++) {
        var seg = segments[si];
        if (segHitsBox(seg[0], seg[1], seg[2], seg[3], rx1, ry1, rx2, ry2)) penalty += 120;
        else if (segHitsBox(seg[0], seg[1], seg[2], seg[3], hx1, hy1, hx2, hy2)) penalty += 12;
      }
      for (var bi = 0; bi < barBoxes.length; bi++) {
        var bb = barBoxes[bi];
        if (boxesOverlap(rx1, ry1, rx2, ry2, bb[0], bb[1], bb[2], bb[3])) penalty += 80;
      }
      for (var hi = 0; hi < hLines.length; hi++) {
        var ly = hLines[hi];
        if (ignoreLinePy !== null && Math.abs(ly - ignoreLinePy) < 0.5) continue;
        if (ly >= ry1 - 2 && ly <= ry2 + 2) penalty += 30;
      }
      return penalty;
    }

    // 1. Place arrow callouts first so horizontal line labels can avoid them.
    var fontPx = compact ? 14 : 17;
    var qFontPx = compact ? 13.5 : 16.5;
    for (var idx = 0; idx < anns.length; idx++) {
      var ann = anns[idx];
      if (!ann || ann.name === 'chart-footer' || ann.xref === 'paper') continue;
      if (hasQuantileAnns && idx < 3) continue;
      if (upd['annotations[' + idx + '].visible'] === false || ann.visible === false) continue;
      var ams = parseDay(ann.x);
      var av = toFiniteNum(ann.y);
      var apy = toPy(av, ann.yref || 'y');
      if (!isFinite(ams) || !isFinite(apy)) continue;
      var apx = (ams - x0) / (x1 - x0) * plotW;
      if (apx < -10 || apx > plotW + 10) continue;
      var plain = String(upd['annotations[' + idx + '].text'] || ann.text || '').replace(/<[^>]+>/g, '');
      var w = textWidth(plain, fontPx, true) + 8;
      var h = compact ? 20 : 23;

      if (ann.showarrow) {
        var arrowCands = [[0, -32], [40, -32], [-40, -32], [0, -48], [52, -20], [-52, -20], [0, 32], [44, 28], [-44, 28]];
        var bestArrow = arrowCands[0], bestArrowScore = Infinity;
        for (var ai = 0; ai < arrowCands.length; ai++) {
          var cand = arrowCands[ai];
          var cx = apx + cand[0], cy = apy + cand[1];
          var rx1 = cx - w / 2, rx2 = cx + w / 2, ry1 = cy - h / 2, ry2 = cy + h / 2;
          var sc = scoreBox(rx1, ry1, rx2, ry2, null) + 0.02 * (Math.abs(cand[0]) + Math.abs(cand[1]));
          if (sc < bestArrowScore) { bestArrowScore = sc; bestArrow = cand; }
        }
        upd['annotations[' + idx + '].ax'] = bestArrow[0];
        upd['annotations[' + idx + '].ay'] = bestArrow[1];
        placedBoxes.push([apx + bestArrow[0] - w / 2, apy + bestArrow[1] - h / 2, apx + bestArrow[0] + w / 2, apy + bestArrow[1] + h / 2]);
      } else {
        var pillCands = [
          [-8, 6, 'right', 'bottom'], [-8, -6, 'right', 'top'],
          [-8, 18, 'right', 'bottom'], [-8, -18, 'right', 'top'],
          [-16, 12, 'right', 'bottom'], [-16, -12, 'right', 'top'],
          [-8, 30, 'right', 'bottom'], [-8, -30, 'right', 'top'],
          [-26, 22, 'right', 'bottom'], [-26, -22, 'right', 'top'],
          [-8, 44, 'right', 'bottom'], [-8, -44, 'right', 'top'],
          [-40, 14, 'right', 'bottom'], [-40, -14, 'right', 'top'],
          [-56, 28, 'right', 'bottom'], [-56, -28, 'right', 'top']
        ];
        var bestPill = pillCands[0], bestPillScore = Infinity, bestPillRect = null;
        for (var ci = 0; ci < pillCands.length; ci++) {
          var pc = pillCands[ci];
          var prx2 = apx + pc[0], prx1 = prx2 - w;
          var pry1 = pc[3] === 'bottom' ? (apy - pc[1] - h) : (apy - pc[1]);
          var pry2 = pry1 + h;
          var psc = scoreBox(prx1, pry1, prx2, pry2, null) + 0.05 * (Math.abs(pc[0]) + Math.abs(pc[1]));
          if (psc < bestPillScore) { bestPillScore = psc; bestPill = pc; bestPillRect = [prx1, pry1, prx2, pry2]; }
        }
        upd['annotations[' + idx + '].xanchor'] = bestPill[2];
        upd['annotations[' + idx + '].xshift'] = bestPill[0];
        upd['annotations[' + idx + '].yanchor'] = bestPill[3];
        upd['annotations[' + idx + '].yshift'] = bestPill[1];
        if (bestPillRect) placedBoxes.push(bestPillRect);
      }
    }

    // 2. Slide quantile reference line labels along each reference line into clearest open gap.
    if (hasQuantileAnns) {
      var s0 = gd.layout && gd.layout.shapes && gd.layout.shapes[0];
      var bandStart = ('shapes[0].x0' in upd) ? Number(upd['shapes[0].x0']) : (s0 && typeof s0.x0 === 'number' ? s0.x0 : 0);
      var bandEnd = ('shapes[0].x1' in upd) ? Number(upd['shapes[0].x1']) : (s0 && typeof s0.x1 === 'number' ? s0.x1 : 1);
      for (var qa = 0; qa < 3; qa++) {
        if (upd['annotations[' + qa + '].visible'] === false) continue;
        var qVal = toFiniteNum(('annotations[' + qa + '].y' in upd) ? upd['annotations[' + qa + '].y'] : anns[qa].y);
        var qPy = toPy(qVal, anns[qa].yref || 'y');
        if (!isFinite(qPy)) continue;
        var qPlain = String(upd['annotations[' + qa + '].text'] || anns[qa].text || '').replace(/<[^>]+>/g, '');
        var qw = textWidth(qPlain, qFontPx, false) + 8;
        var qh = compact ? 19 : 22;
        var qwFrac = qw / plotW;
        var minFrac = Math.min(bandEnd - 0.01, bandStart + 0.012);
        var maxFrac = Math.max(minFrac, bandEnd - qwFrac - 0.012);
        var steps = 40;
        var preferBelow = qa === 2;
        var bestQ = null, bestQScore = Infinity, bestQRect = null;
        for (var st = 0; st <= steps; st++) {
          var frac = minFrac + (maxFrac - minFrac) * (st / steps);
          var qx1 = frac * plotW, qx2 = qx1 + qw;
          var sides = preferBelow ? [['top', -4], ['bottom', 4]] : [['bottom', 4], ['top', -4]];
          for (var sd = 0; sd < sides.length; sd++) {
            var yAnc = sides[sd][0], ySh = sides[sd][1];
            var qy1 = yAnc === 'bottom' ? (qPy - ySh - qh) : (qPy - ySh);
            var qy2 = qy1 + qh;
            var qsc = scoreBox(qx1, qy1, qx2, qy2, qPy) + frac * 1.5 + sd * 0.25;
            if (qsc < bestQScore) {
              bestQScore = qsc;
              bestQ = {frac: frac, yAnchor: yAnc, yShift: ySh};
              bestQRect = [qx1, qy1, qx2, qy2];
            }
          }
        }
        if (bestQ) {
          upd['annotations[' + qa + '].x'] = bestQ.frac;
          upd['annotations[' + qa + '].xanchor'] = 'left';
          upd['annotations[' + qa + '].xshift'] = 0;
          upd['annotations[' + qa + '].yanchor'] = bestQ.yAnchor;
          upd['annotations[' + qa + '].yshift'] = bestQ.yShift;
          placedBoxes.push(bestQRect);
        }
      }
    }
  }
  var initialRanges = {};
  var initialLog = {};
  var axes = Object.keys(gd.layout).filter(function(key) { return /^yaxis[0-9]*$/.test(key); });
  axes.forEach(function(k) {
    if (gd.layout && gd.layout[k]) {
      initialLog[k] = gd.layout[k].type === 'log';
      if (gd.layout[k].range) {
        initialRanges[k] = gd.layout[k].range.slice();
      }
    }
  });
  function parseDay(v) {
    if (v === undefined || v === null) return NaN;
    if (typeof v === 'number' || v instanceof Date) return Number(v);
    var s = String(v).replace(' ', 'T');
    if (s.length === 10) s += 'T00:00:00';
    if (/^\d{4}-\d{2}-\d{2}T[\d:.]+$/.test(s)) s += 'Z';
    return Date.parse(s);
  }
  function fmtDay(v) {
    return new Date(parseDay(v)).toISOString().slice(0, 10);
  }
  function toFiniteNum(raw) {
    if (raw === null || raw === undefined || raw === '') return NaN;
    var n = Number(raw);
    return isFinite(n) ? n : NaN;
  }
  function getTraceY(tr) {
    if (!tr || !tr.y) return [];
    if (Array.isArray(tr.y) || ArrayBuffer.isView(tr.y)) return tr.y;
    if (tr.y && tr.y.bdata && typeof atob === 'function') {
      var bin = atob(tr.y.bdata);
      var bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      if (tr.y.dtype === 'f8') return new Float64Array(bytes.buffer);
      if (tr.y.dtype === 'f4') return new Float32Array(bytes.buffer);
      if (tr.y.dtype === 'i4') return new Int32Array(bytes.buffer);
    }
    return [];
  }
  var Z80 = 0.8416212335729143;
  function normalCdf(z) {
    if (!isFinite(z)) return NaN;
    var sign = z < 0 ? -1 : 1;
    var x = Math.abs(z) / Math.SQRT2;
    var t = 1.0 / (1.0 + 0.3275911 * x);
    var y = 1.0 - (((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t) * Math.exp(-x * x);
    return 0.5 * (1.0 + sign * y);
  }
  function normalStats(vals) {
    var n = vals.length;
    if (!n) return null;
    var sum = 0;
    for (var i = 0; i < n; i++) sum += vals[i];
    var mean = sum / n;
    var sq = 0;
    for (var j = 0; j < n; j++) { var d = vals[j] - mean; sq += d * d; }
    var std = n >= 2 ? Math.sqrt(sq / (n - 1)) : 0;
    return {
      mean: mean,
      std: std,
      q20: mean - Z80 * std,
      q50: mean,
      q80: mean + Z80 * std
    };
  }
  function normalPct(stats, val) {
    if (!stats || !isFinite(val)) return NaN;
    if (stats.std <= 0) return val === stats.mean ? 50.0 : (val > stats.mean ? 100.0 : 0.0);
    return normalCdf((val - stats.mean) / stats.std) * 100.0;
  }
  function fmtPrice(v, isCap) {
    var dec = (!isCap && v >= 100) ? 0 : 2;
    return Number(v).toLocaleString('en-US', {minimumFractionDigits: dec, maximumFractionDigits: dec});
  }
  function commonVisibleBounds(traces, start, end) {
    var counts = new Map();
    traces.forEach(function(tr, traceIndex) {
      var values = getTraceY(tr);
      (tr.x || []).forEach(function(date, i) {
        var day = parseDay(date);
        if (day >= start && day <= end && toFiniteNum(values[i]) > 0) {
          if ((counts.get(day) || 0) === traceIndex) counts.set(day, traceIndex + 1);
        }
      });
    });
    var first = Infinity, last = -Infinity;
    counts.forEach(function(count, day) {
      if (count !== traces.length) return;
      first = Math.min(first, day);
      last = Math.max(last, day);
    });
    return [first, last];
  }
  var fullRange = gd.layout.xaxis && gd.layout.xaxis.range;
  var dataMinMs = fullRange ? parseDay(fullRange[0]) : Infinity;
  var dataMaxMs = fullRange ? parseDay(fullRange[1]) : -Infinity;
  if (!fullRange) {
    (gd.data || []).forEach(function(tr) {
      (tr.x || []).forEach(function(x) {
        var ms = parseDay(x);
        if (isFinite(ms)) {
          dataMinMs = Math.min(dataMinMs, ms);
          dataMaxMs = Math.max(dataMaxMs, ms);
        }
      });
    });
  }
  function niceGridForN(dLo, dHi, n, zeroBase, intOnly) {
    if (zeroBase && dLo >= 0) dLo = 0.0;
    if (dHi <= dLo) dHi = dLo + (Math.abs(dLo) * 0.1 || 1.0);
    var span = dHi - dLo;
    var rawStep = span / n;
    var mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
    var mults = [1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0];
    var strictInt = !!(intOnly && span >= n);
    var best = null;
    for (var intRelax = 0; intRelax < (strictInt ? 2 : 1) && !best; intRelax++) {
      var needInt = strictInt && intRelax === 0;
      for (var pass = 0; pass < 2 && !best; pass++) {
        for (var k = 1; k <= 10; k *= 10) {
          for (var mi = 0; mi < mults.length; mi++) {
            var s = Math.round(mults[mi] * mag * k * 1e9) / 1e9;
            if (!(s > 0)) continue;
            if (needInt && Math.abs(s - Math.round(s)) > 1e-6) continue;
            var lo = (zeroBase && dLo >= 0) ? 0.0 : Math.floor(dLo / s) * s;
            if (needInt && Math.abs(lo - Math.round(lo)) > 1e-6) continue;
            var hi = lo + n * s;
            if (hi >= dHi - 1e-9 * Math.abs(hi || 1)) {
              var padLo = (dLo - lo) / (hi - lo);
              var padHi = (hi - dHi) / (hi - lo);
              if (pass === 0 && (((!(zeroBase && lo === 0.0)) && padLo < 0.03) || padHi < 0.03)) continue;
              var fill = span / (hi - lo);
              if (!best || fill > best.fill) best = {fill: fill, lo: lo, hi: hi, step: s};
            }
          }
        }
      }
    }
    return best || {fill: 0.5, lo: dLo, hi: dHi, step: rawStep};
  }
  function alignDualYAxes(d1Lo, d1Hi, d2Lo, d2Hi, zero1, zero2, int1, int2) {
    var best = null;
    [5, 6, 4].forEach(function(n) {
      var g1 = niceGridForN(d1Lo, d1Hi, n, zero1, int1);
      var g2 = niceGridForN(d2Lo, d2Hi, n, zero2, int2);
      var bonus = n === 5 ? 0.04 : (n === 6 ? 0.02 : 0.0);
      var sc = Math.min(g1.fill, g2.fill) + 0.3 * (g1.fill + g2.fill) + bonus;
      if (!best || sc > best.score) best = {score: sc, n: n, g1: g1, g2: g2};
    });
    return best;
  }
  function syncChart(ev, initial) {
    if (syncing || !ev) return;
    var hasXChange = Object.keys(ev).some(function(k) { return /^xaxis\.(range|autorange)/.test(k); });
    var hasModeChange = 'meta.quantile_mode' in ev || 'meta.band_mode' in ev || 'meta.y_range_mode' in ev || 'yaxis.type' in ev;
    if (!initial && !hasXChange && !hasModeChange) return;

    var xr = gd.layout.xaxis && gd.layout.xaxis.range;
    var hasRange = !!(xr && xr.length >= 2 && !(ev['xaxis.autorange'] || (gd.layout.xaxis && gd.layout.xaxis.autorange)));
    var x0 = hasRange ? parseDay(xr[0]) : -Infinity;
    var x1 = hasRange ? parseDay(xr[1]) : Infinity;
    if (hasRange && (isNaN(x0) || isNaN(x1))) return;
    var isFullX = !hasRange || (x0 <= dataMinMs && x1 >= dataMaxMs);

    var upd = {};
    var bounds = {};
    var zeroAxes = {};
    (gd.data || []).forEach(function(tr) {
      var yArr = getTraceY(tr);
      if (!tr.x || !yArr.length || tr.meta === 'short-gap' || tr.visible === false || tr.visible === 'legendonly') return;
      var axKey = (tr.yaxis && tr.yaxis !== 'y') ? ('yaxis' + tr.yaxis.slice(1)) : 'yaxis';
      var isBar = tr.type === 'bar';
      var isStep = tr.line && tr.line.shape === 'hv';
      var isLog = gd.layout[axKey] && gd.layout[axKey].type === 'log';
      if (isBar || tr.fill === 'tozeroy') zeroAxes[axKey] = true;
      for (var i = 0; i < tr.x.length; i++) {
        var xv = parseDay(tr.x[i]);
        var yv = toFiniteNum(yArr[i]);
        var halfWidth = isBar && typeof tr.width === 'number' ? tr.width / 2 : 0;
        var crossesStart = isStep && xv < x0 && i + 1 < tr.x.length && parseDay(tr.x[i + 1]) > x0;
        if (isFinite(yv) && (!isLog || yv > 0) && ((xv + halfWidth >= x0 && xv - halfWidth <= x1) || crossesStart)) {
          if (!bounds[axKey]) bounds[axKey] = [yv, yv];
          else {
            if (yv < bounds[axKey][0]) bounds[axKey][0] = yv;
            if (yv > bounds[axKey][1]) bounds[axKey][1] = yv;
          }
        }
      }
    });

    var meta = gd.layout && gd.layout.meta;
    if (meta && meta.index_earnings) zeroAxes.yaxis = true;
    var rangeMode = ev['meta.y_range_mode'] || (meta && meta.y_range_mode);
    var visibleBand = null;

    if (meta && meta.full_stats && gd.data && gd.data.length) {
      var mode = ev['meta.quantile_mode'] || meta.quantile_mode || 'window';
      var useSigma = (ev['meta.band_mode'] || meta.band_mode) === 'sigma';
      var tr0 = gd.data[0];
      var y0Arr = getTraceY(tr0);
      var visVals = [], visFirstDay = null, visLastDay = null;
      var visFirstMs = Infinity, visLastMs = -Infinity;
      for (var i = 0; i < (tr0.x || []).length; i++) {
        var xd = parseDay(tr0.x[i]);
        var yv = toFiniteNum(y0Arr[i]);
        if (xd >= x0 && xd <= x1 && isFinite(yv)) {
          visVals.push(yv);
          if (xd < visFirstMs) { visFirstMs = xd; visFirstDay = fmtDay(tr0.x[i]); }
          if (xd > visLastMs) { visLastMs = xd; visLastDay = fmtDay(tr0.x[i]); }
        }
      }
      var fs = meta.full_stats;
      var metricStart = fs.metric_start || fs.start;
      var metricEnd = fs.metric_end || fs.end;
      var u = meta.unit_suffix || '';
      var spanDays = (visLastMs - visFirstMs) / 86400000;
      var minWindowDays = Number(meta.min_window_days || 0);
      var tooShortForQuantile = false;
      var q20, q50, q80, pct, modeTag;
      var cur = visVals.length ? visVals[visVals.length - 1] : NaN;
      var nonPositive = meta.positive_only && cur <= 0;

      var spanText, modeName;
      if (mode === 'full') {
        q20 = toFiniteNum(fs.q20); q50 = toFiniteNum(fs.q50); q80 = toFiniteNum(fs.q80);
        if (isFullX) {
          pct = toFiniteNum(fs.pct);
        } else if (isFinite(cur) && !nonPositive) {
          var fullPool = Array.from(y0Arr, toFiniteNum).filter(function(v) { return isFinite(v) && (!meta.positive_only || v > 0); });
          pct = normalPct(normalStats(fullPool), cur);
        }
        spanText = metricStart + ' ~ ' + metricEnd;
        modeName = '全历史分位';
      } else {
        var pool = visVals.filter(function(v) { return !meta.positive_only || v > 0; });
        if (minWindowDays > 0 && spanDays < minWindowDays) {
          tooShortForQuantile = true;
          modeTag = '窗口过短，不统计区间分位';
        } else if (pool.length < 5) {
          tooShortForQuantile = true;
          modeTag = '可见有效样本不足，不统计区间分位';
        } else {
          var norm = normalStats(pool);
          q20 = norm.q20;
          q50 = norm.q50;
          q80 = norm.q80;
          if (!nonPositive) pct = normalPct(norm, cur);
          spanText = isFullX ? fs.start + ' ~ ' + fs.end : visFirstDay + ' ~ ' + visLastDay;
          modeName = isFullX ? '历史分位' : '区间分位';
        }
      }

      if (meta.has_quantile_band) {
        var showBand = isFinite(q20) && isFinite(q50) && isFinite(q80);
        var bandStart = 0, bandEnd = 1;
        if (hasRange && (x0 < parseDay(metricStart) || x1 > parseDay(metricEnd))) {
          showBand = showBand && visVals.length > 0;
          if (showBand && x1 > x0) {
            if (x0 < parseDay(metricStart)) bandStart = (visFirstMs - x0) / (x1 - x0);
            if (x1 > parseDay(metricEnd)) bandEnd = (visLastMs - x0) / (x1 - x0);
          }
        }
        for (var s = 0; s < 4; s++) {
          upd['shapes[' + s + '].visible'] = showBand;
          upd['shapes[' + s + '].x0'] = bandStart;
          upd['shapes[' + s + '].x1'] = bandEnd;
        }
        for (var a = 0; a < 3; a++) {
          upd['annotations[' + a + '].visible'] = showBand;
          upd['annotations[' + a + '].x'] = bandStart;
        }
        if (showBand) {
          // The normal P20/P80 bounds are 0.8416 sample standard deviations from the mean.
          var lower = useSigma ? q50 + (q20 - q50) / Z80 : q20;
          var upper = useSigma ? q50 + (q80 - q50) / Z80 : q80;
          visibleBand = [lower, upper];
          upd['shapes[0].name'] = useSigma ? '均值 ±1σ 区间' : '20%~80%分位带';
          upd['shapes[0].y0'] = lower; upd['shapes[0].y1'] = upper;
          upd['shapes[1].y0'] = upper; upd['shapes[1].y1'] = upper;
          upd['shapes[2].y0'] = q50; upd['shapes[2].y1'] = q50;
          upd['shapes[3].y0'] = lower; upd['shapes[3].y1'] = lower;
          upd['annotations[0].y'] = upper;
          upd['annotations[0].text'] = (useSigma ? '均值 +1σ: ' : '80%分位: ') + upper.toFixed(2) + u;
          upd['annotations[1].y'] = q50; upd['annotations[1].text'] = '均值: ' + q50.toFixed(2) + u;
          upd['annotations[2].y'] = lower;
          upd['annotations[2].text'] = (useSigma ? '均值 −1σ: ' : '20%分位: ') + lower.toFixed(2) + u;
        }
      }

      var pFirst = null, pLast = null, pFirstDay, pLastDay;
      if (meta.has_price && gd.data.length > 1) {
        var tr1 = gd.data[1];
        var y1Arr = getTraceY(tr1);
        for (var k = 0; k < (tr1.x || []).length; k++) {
          var xd1 = parseDay(tr1.x[k]);
          var yv1 = toFiniteNum(y1Arr[k]);
          if (xd1 >= x0 && xd1 <= x1 && isFinite(yv1)) {
            if (pFirst === null) {
              pFirst = yv1;
              pFirstDay = fmtDay(tr1.x[k]);
            }
            pLast = yv1;
            pLastDay = fmtDay(tr1.x[k]);
          }
        }
      }

      var titleGap = "<br><span style='font-size:12px;'>\u200b</span><br>";
      var sub;
      var activeStart = hasRange ? fmtDay(x0) : fs.start;
      var activeEnd = hasRange ? fmtDay(x1) : fs.end;
      var headerSpan = spanText || (visFirstDay ? (visFirstDay + ' ~ ' + visLastDay) : (activeStart + ' ~ ' + activeEnd));
      var spanBadge = "<b style='font-size:21px;color:#1E293B;'>" + headerSpan + "</b>";
      if (isFinite(cur)) {
        var percentile = nonPositive ? '不适用(非正值)' : (isFinite(pct) ? pct.toFixed(1) + '%' : '不适用');
        if (isFinite(q50)) {
          sub = spanBadge + "  |  " + modeName + ": <b style='font-size:25px;color:" + meta.metric_color + ";'>" + percentile + "</b>";
        } else if (nonPositive) {
          sub = spanBadge + "  |  分位: <b>不适用(非正值)</b>" + (tooShortForQuantile ? " · " + modeTag : "");
        } else {
          sub = spanBadge + "  |  " + modeTag;
        }
      } else {
        sub = spanBadge + "  |  可见区间无" + meta.metric_label + "数据";
      }
      if (isFinite(cur)) {
        sub += "  |  " + meta.metric_label + " <b style='color:" + meta.metric_color + ";'>" + cur.toFixed(2) + u + "</b>";
        if (visLastDay !== fs.end) sub += (isFullX ? "（截至 " : " 区间末值(") + visLastDay + (isFullX ? "）" : ")");
      }
      if (pLast !== null) {
        var pText = fmtPrice(pLast, meta.is_cap || meta.price_unit === '元');
        sub += "  |  " + meta.price_label + " <b style='color:" + meta.price_color + ";'>" + pText + " " + meta.price_unit + "</b>";
        if (pLastDay !== fs.end) sub += " 区间末值(" + pLastDay + ")";
        if (meta.price_return_note && pFirst > 0 && pFirstDay !== pLastDay) {
          var priceChange = (pLast / pFirst - 1) * 100;
          var priceSpan = pFirstDay + ' ~ ' + pLastDay;
          sub += "  |  " + meta.price_return_note + " " + (priceChange >= 0 ? "+" : "") + priceChange.toFixed(1) + "%";
          if (priceSpan !== headerSpan) sub += ' (' + priceSpan + ')';
        }
      }
      upd['title.text'] = meta.title_html + titleGap + "<span style='font-size:19px;color:#475569;'>" + sub + "</span>";
    } else if (meta && meta.market_cap_summary && gd.data.length > 1) {
      upd['title.text'] = meta.full_title;
      if (!isFullX) {
        var cap = gd.data[1];
        var caps = getTraceY(cap);
        var rightLabel = meta.right_label || '总市值';
        var summaryUnit = meta.summary_unit || '亿元';
        var metricPrefix = meta.metric_prefix || '当时已披露';
        var summary = '可见区间无' + rightLabel + '数据';
        var capFirstDay = null, capLastDay = null, capRow = null, capLastVal = null;
        for (var capIdx = 0; capIdx < cap.x.length; capIdx++) {
          var capDate = parseDay(cap.x[capIdx]);
          var capValue = toFiniteNum(caps[capIdx]);
          if (capDate < x0 || capDate > x1 || !isFinite(capValue)) continue;
          if (!capFirstDay) capFirstDay = fmtDay(cap.x[capIdx]);
          capLastDay = fmtDay(cap.x[capIdx]);
          capRow = cap.customdata[capIdx];
          capLastVal = capValue;
        }
        if (capRow) {
          var ratio = toFiniteNum(capRow[0]), metric = toFiniteNum(capRow[2]);
          var period = capRow[1] ? ' (' + capRow[1] + ')' : '';
          summary = "<b style='font-size:21px;color:#1E293B;'>" + capFirstDay + " ~ " + capLastDay + "</b>  |  " +
            meta.ratio_label + ": <b style='font-size:25px;color:" + meta.cap_color + ";'>" + (isFinite(ratio) ? ratio.toFixed(2) + 'x' : '不适用') + "</b>  |  " +
            metricPrefix + meta.metric_label + period + ": <b style='font-size:22px;color:" + meta.metric_color + ";'>" + (isFinite(metric) ? fmtPrice(metric, true) + ' ' + summaryUnit : '无数据') + "</b>";
          if (capLastDay < fmtDay(dataMaxMs)) {
            summary += "  |  <span style='color:#64748B;'>末值(" + capLastDay + ") " + rightLabel + ": " + fmtPrice(capLastVal, true) + " " + summaryUnit + "</span>";
          }
        }
        upd['title.text'] = meta.title_html + "<br><span style='font-size:12px;'>\u200b</span><br><span style='font-size:19px;color:#475569;'>" + summary + "</span>";
      }
    } else if (meta && meta.drawdown_summary && gd.data.length) {
      upd['title.text'] = meta.full_title;
      if (!isFullX) {
        var drawdown = gd.data[0], drawdowns = getTraceY(drawdown);
        var minimum = Infinity, peak = 0, minDate = null, periodStart = null, periodEnd = null, lastDrawdown;
        for (var ddIdx = 0; ddIdx < drawdown.x.length; ddIdx++) {
          var ddDate = parseDay(drawdown.x[ddIdx]);
          var ddValue = toFiniteNum(drawdowns[ddIdx]);
          var price = toFiniteNum(drawdown.customdata[ddIdx]);
          if (ddDate < x0 || ddDate > x1 || !isFinite(ddValue) || !(price > 0)) continue;
          var ddStr = fmtDay(drawdown.x[ddIdx]);
          if (!periodStart) periodStart = ddStr;
          peak = Math.max(peak, price);
          var windowDrawdown = (price / peak - 1) * 100;
          if (windowDrawdown < minimum) { minimum = windowDrawdown; minDate = ddStr; }
          periodEnd = ddStr;
          lastDrawdown = ddValue;
        }
        var drawdownSummary = periodEnd
          ? "<b style='font-size:21px;color:#1E293B;'>" + periodStart + " ~ " + periodEnd + "</b>  |  区间最大回撤: <b style='font-size:25px;color:#C45146;'>" + minimum.toFixed(2) + "%</b> (<b style='color:#1E293B;'>" + minDate + "</b>)  |  <span style='color:#64748B;'>历史回撤末值 " + lastDrawdown.toFixed(2) + "%</span>"
          : '可见区间无回撤数据';
        upd['title.text'] = meta.title_html + "<br><span style='font-size:12px;'>\u200b</span><br><span style='font-size:19px;color:#475569;'>" + drawdownSummary + "</span>";
      }
    } else if (meta && meta.has_comparison && gd.data && gd.data.length) {
      if (isFullX) {
        upd['title.text'] = meta.title_html + "<br><span style='font-size:12px;'>\u200b</span><br><span style='font-size:19px;color:#475569;'>" + meta.full_subtitle + "</span>";
      } else {
        var cmpParts = [];
        var commonBounds = commonVisibleBounds(gd.data, x0, x1);
        var d0 = commonBounds[0], d1 = commonBounds[1];
        if (d1 > d0) gd.data.forEach(function(tr) {
          var yArr = getTraceY(tr);
          var firstY = null, lastY = null, peak = 0, mdd = 0;
          for (var i = 0; i < tr.x.length; i++) {
            var xd = parseDay(tr.x[i]);
            var yv = toFiniteNum(yArr[i]);
            if (xd >= d0 && xd <= d1 && yv > 0) {
              if (xd === d0) firstY = yv;
              if (xd === d1) lastY = yv;
              peak = Math.max(peak, yv);
              mdd = Math.min(mdd, yv / peak - 1);
            }
          }
          if (firstY > 0 && lastY > 0) {
            var yrs = (d1 - d0) / (365.25 * 86400000);
            var tot = (lastY / firstY - 1.0) * 100.0;
            var statStr = yrs >= 1.0 ? ("CAGR <b style='color:#1E293B;'>" + ((Math.pow(lastY / firstY, 1.0 / yrs) - 1.0) * 100.0).toFixed(2) + "%</b>") : ("区间收益 <b style='color:#1E293B;'>" + (tot >= 0 ? '+' : '') + tot.toFixed(1) + "%</b>");
            cmpParts.push(tr.name + ': ' + statStr + ' · 回撤 ' + (mdd * 100.0).toFixed(1) + '%');
          }
        });
        var rngTag = "  <span style='color:#64748B;'>[曲线基准:" + meta.full_start + "=100]</span>";
        var cmpSpan = d1 > d0 ? "<b style='font-size:21px;color:#1E293B;'>" + fmtDay(d0) + " ~ " + fmtDay(d1) + "</b>" : '';
        var comparison = '可见区间内的共同交易日不足两个';
        if (cmpParts.length >= 4) {
          var cmpRows = [];
          for (var ci = 0; ci < cmpParts.length; ci += 3) cmpRows.push(cmpParts.slice(ci, ci + 3).join('  |  '));
          cmpRows[cmpRows.length - 1] += rngTag;
          comparison = cmpSpan + '<br>' + cmpRows.join('<br>');
        } else if (cmpParts.length) {
          comparison = cmpSpan + '  |  ' + cmpParts.join('  |  ') + rngTag;
        }
        upd['title.text'] = meta.title_html + "<br><span style='font-size:12px;'>\u200b</span><br><span style='font-size:19px;color:#475569;'>" + comparison + "</span>";
      }
    }

    if (initial || hasXChange || hasModeChange) {
      var focusRange = meta && meta.focus_range;
      var rawYBounds = {};
      axes.forEach(function(axKey) {
        var initialR = initialRanges[axKey];
        var focus = (axKey === 'yaxis' && focusRange) ? focusRange : initialR;
        var isLog = (axKey === 'yaxis' && ev['yaxis.type']) ? (ev['yaxis.type'] === 'log') : (gd.layout[axKey].type === 'log');
        var valuationAxis = axKey === 'yaxis' && rangeMode;
        var band = axKey === 'yaxis' && visibleBand;
        var range = bounds[axKey];

        if (isFullX && valuationAxis && rangeMode === 'focus' && focus) {
          range = focus.slice();
          if (range && band) range = [Math.min(range[0], band[0]), Math.max(range[1], band[1])];
        } else if (isFullX && initialR && isLog === !!initialLog[axKey] && (!valuationAxis || rangeMode !== 'focus')) {
          range = initialR.slice();
          if (range && band) range = [Math.min(range[0], band[0]), Math.max(range[1], band[1])];
        } else if (range || band) {
          range = (range || band).slice();
          if (valuationAxis && rangeMode === 'focus' && focus && range[1] >= focus[0] && range[0] <= focus[1]) {
            range = [Math.max(range[0], focus[0]), Math.min(range[1], focus[1])];
          }
          if (band) range = [Math.min(range[0], band[0]), Math.max(range[1], band[1])];
          if (isLog) range = range.map(Math.log10);
          var lo = zeroAxes[axKey] && !isLog ? Math.min(0, range[0]) : range[0];
          var hi = zeroAxes[axKey] && !isLog ? Math.max(0, range[1]) : range[1];
          var pad = hi > lo ? (hi - lo) * 0.09 : (isLog ? 0.05 : (Math.abs(hi) * 0.09 || 1));
          var lower = !isLog && lo >= 0 ? Math.max(0, lo - pad) : lo - pad;
          range = [lower, hi + pad];
        } else {
          range = initialR ? initialR.slice() : null;
        }
        if (bounds[axKey] && !isLog) {
          var b = bounds[axKey].slice();
          if (valuationAxis && rangeMode === 'focus' && focus && b[1] >= focus[0] && b[0] <= focus[1]) {
            b = [Math.max(b[0], focus[0]), Math.min(b[1], focus[1])];
          }
          if (band) b = [Math.min(b[0], band[0]), Math.max(b[1], band[1])];
          rawYBounds[axKey] = b;
        }
        if (range) upd[axKey + '.range'] = range;
        upd[axKey + '.autorange'] = !range;
      });

      var isLog1 = (ev['yaxis.type'] || (gd.layout.yaxis && gd.layout.yaxis.type)) === 'log';
      var isLog2 = gd.layout.yaxis2 && gd.layout.yaxis2.type === 'log';
      if (axes.length >= 2 && rawYBounds.yaxis && rawYBounds.yaxis2 && !isLog1 && !isLog2) {
        var fmt1 = gd.layout.yaxis && gd.layout.yaxis._origTickFmt !== undefined
          ? gd.layout.yaxis._origTickFmt
          : (gd.layout.yaxis && gd.layout.yaxis.tickformat);
        if (gd.layout.yaxis && gd.layout.yaxis._origTickFmt === undefined) gd.layout.yaxis._origTickFmt = fmt1;
        var fmt2 = gd.layout.yaxis2 && gd.layout.yaxis2._origTickFmt !== undefined
          ? gd.layout.yaxis2._origTickFmt
          : (gd.layout.yaxis2 && gd.layout.yaxis2.tickformat);
        if (gd.layout.yaxis2 && gd.layout.yaxis2._origTickFmt === undefined) gd.layout.yaxis2._origTickFmt = fmt2;
        var int1 = fmt1 === ',.0f' || fmt1 === '.0f';
        var int2 = fmt2 === ',.0f' || fmt2 === '.0f';
        var aligned = alignDualYAxes(
          rawYBounds.yaxis[0], rawYBounds.yaxis[1],
          rawYBounds.yaxis2[0], rawYBounds.yaxis2[1],
          !!zeroAxes.yaxis, !!zeroAxes.yaxis2,
          int1, int2
        );
        upd['yaxis.range'] = [aligned.g1.lo, aligned.g1.hi];
        upd['yaxis.tick0'] = aligned.g1.lo;
        upd['yaxis.dtick'] = aligned.g1.step;
        upd['yaxis.tickmode'] = 'linear';
        upd['yaxis.autorange'] = false;
        if (int1) upd['yaxis.tickformat'] = Math.abs(aligned.g1.step - Math.round(aligned.g1.step)) > 1e-6 ? ',.1f' : fmt1;
        upd['yaxis2.range'] = [aligned.g2.lo, aligned.g2.hi];
        upd['yaxis2.tick0'] = aligned.g2.lo;
        upd['yaxis2.dtick'] = aligned.g2.step;
        upd['yaxis2.tickmode'] = 'linear';
        upd['yaxis2.autorange'] = false;
        if (int2) upd['yaxis2.tickformat'] = Math.abs(aligned.g2.step - Math.round(aligned.g2.step)) > 1e-6 ? ',.1f' : fmt2;
      }
    }

    if (upd['title.text']) {
      displayTitle = upd['title.text'];
    }
    var pres = computePresentation();
    if (pres) {
      Object.assign(upd, pres.patch);
      placeNonOverlappingAnnotations(upd, pres);
    }
    if (Object.keys(upd).length) {
      syncing = true;
      Plotly.relayout(gd, upd).then(function() { syncing = false; }, function() { syncing = false; });
    }
  }
  function applyPresentationAndLabels() {
    var pres = computePresentation();
    if (!pres) return;
    var patch = Object.assign({}, pres.patch);
    placeNonOverlappingAnnotations(patch, pres);
    Plotly.relayout(gd, patch);
  }
  gd.on('plotly_relayout', syncChart);
  syncChart({}, true);
  var resizeFrame;
  window.addEventListener('resize', function() {
    cancelAnimationFrame(resizeFrame);
    resizeFrame = requestAnimationFrame(applyPresentationAndLabels);
  });
})();
