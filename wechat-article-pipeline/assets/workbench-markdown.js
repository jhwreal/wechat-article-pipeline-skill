    function escapeHtml(str) {
      return str
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    function isSafeMarkdownUrl(value, image) {
      const candidate = String(value || '').trim();
      const schemeProbe = candidate.replace(/[\u0000-\u0020\u007f]+/g, '').toLowerCase();
      const scheme = schemeProbe.match(/^([a-z][a-z0-9+.-]*):/);
      if (!scheme) return true;
      if (scheme[1] === 'http' || scheme[1] === 'https') return true;
      if (!image && scheme[1] === 'mailto') return true;
      return image && scheme[1] === 'data' && schemeProbe.startsWith('data:image' + '/');
    }

    function inlineFormat(text) {
      // Protect literal punctuation and code before interpreting emphasis/links.
      // Input has already been HTML-escaped by the block renderer.
      const codeSpans = [];
      const protectedText = text.replace(/\\(&amp;|&lt;|&gt;|&quot;|&#39;|[!-/:-@\[-`{-~])|`([^`]+)`/g,
        (_match, escaped, code) => {
          if (escaped !== undefined) {
            return escaped.startsWith('&') ? escaped : `&#${escaped.charCodeAt(0)};`;
          }
          codeSpans.push(`<code>${code}</code>`);
          return `\u0000INLINE_CODE_${codeSpans.length - 1}\u0000`;
        });
      return protectedText
        .replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (_match, alt, url) => (
          isSafeMarkdownUrl(url, true) ? `<img alt="${alt}" src="${url}" />` : alt
        ))
        .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_match, label, url) => (
          isSafeMarkdownUrl(url, false)
            ? `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`
            : label
        ))
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
        .replace(/==([^=\n]+)==/g, '<span class="inline-accent" data-md-accent="mark">$1</span>')
        .replace(/(^|[\s（(“‘])'([^'\n]{1,80})'(?![\w])/g, '$1<span class="inline-accent" data-md-accent="quote">&#39;$2&#39;</span>')
        .replace(/\*([^*]+)\*/g, '<em>$1</em>')
        .replace(/\u0000INLINE_CODE_(\d+)\u0000/g, (_match, index) => codeSpans[Number(index)]);
    }

    function getMarkdownBlocks(md) {
      const normalized = md.replace(/\r\n?/g, '\n');
      const lines = normalized.split('\n');
      const lineOffsets = [];
      const blocks = [];
      let current = [];
      let startLine = 1;
      let startOffset = 0;
      let inCodeFence = false;

      let offset = 0;
      lines.forEach((line, index) => {
        lineOffsets[index] = offset;
        offset += line.length + (index < lines.length - 1 ? 1 : 0);
      });

      const pushCurrent = () => {
        if (!current.length) return;
        const text = current.join('\n');
        blocks.push({
          text,
          startLine,
          endLine: startLine + current.length - 1,
          startOffset,
          endOffset: startOffset + text.length
        });
        current = [];
      };

      lines.forEach((line, index) => {
        const lineNo = index + 1;
        const trimmed = line.trim();

        const heading = !inCodeFence && /^#{1,6}\s/.test(trimmed);
        if (heading) pushCurrent();
        if (!current.length) {
          startLine = lineNo;
          startOffset = lineOffsets[index];
        }

        if (inCodeFence) {
          current.push(line);
          if (/^```/.test(trimmed)) inCodeFence = false;
          return;
        }

        if (!trimmed) {
          pushCurrent();
          return;
        }

        current.push(line);
        if (heading) pushCurrent();
        if (/^```/.test(trimmed)) inCodeFence = true;
      });

      pushCurrent();
      return { blocks, lineCount: lines.length || 1 };
    }

    function previewBlockAttributes(source, blockIndex) {
      return `class="preview-block" data-source-line="${source.startLine}" data-source-end-line="${source.endLine}" data-source-start="${source.startOffset}" data-source-end="${source.endOffset}" data-source-block="${blockIndex}"`;
    }

    function measureCellVisualWidth(rawCell) {
      const plain = String(rawCell || '')
        .replace(/\*\*|==|`/g, '')
        .replace(/(^|\s)\*|\*(\s|$)/g, '$1$2')
        .trim();
      const parts = plain.split(/<br\s*\/?>/i).map(part => part.trim()).filter(Boolean);
      const lineWidth = text => {
        let width = 0;
        for (const ch of text) {
          width += ch.charCodeAt(0) > 255 ? 2 : 1;
        }
        return width;
      };
      if (!parts.length) return 2;
      const widths = parts.map(lineWidth);
      const maxLine = Math.max(...widths);
      if (parts.length > 1) return Math.max(4, Math.round(maxLine * 1.15));
      return Math.max(2, widths[0]);
    }

    function computeTableColumnWidths(rawHeader, rawBody) {
      const colCount = rawHeader.length;
      if (colCount < 2 || colCount > 4) return null;
      const referenceWidth = colCount === 2 ? 288 : 320;
      const [minimum, limit] = {2: [24, 15], 3: [13, 12], 4: [16, 8]}[colCount];
      const demands = [];
      const floors = [];
      for (let col = 0; col < colCount; col++) {
        const headerW = measureCellVisualWidth(rawHeader[col]);
        const bodyWs = rawBody
          .map(row => measureCellVisualWidth(row[col] || ''))
          .sort((a, b) => a - b);
        const p85 = bodyWs.length
          ? bodyWs[Math.min(bodyWs.length - 1, Math.floor((bodyWs.length - 1) * 0.85))]
          : headerW;
        const typical = Math.max(headerW, p85, 4);
        demands.push(Math.pow(typical, 0.65));
        // Budget 7px per half glyph plus cell padding. Ignore long outliers.
        const longest = Math.max(typical, bodyWs.at(-1) || 0);
        const label = longest <= limit ? longest : typical;
        const labelPct = Math.ceil((label * 7 + (colCount === 2 ? 14 : 10)) * 100 / referenceWidth);
        floors.push(label <= limit ? Math.max(minimum, labelPct) : minimum);
      }
      const locked = new Array(colCount).fill(false);
      let remainingPct = 100;
      let changed = true;
      const pcts = new Array(colCount).fill(0);
      while (changed) {
        changed = false;
        const freeSum = demands.reduce((sum, value, idx) => sum + (locked[idx] ? 0 : value), 0) || 1;
        for (let idx = 0; idx < colCount; idx++) {
          if (locked[idx]) continue;
          const share = (demands[idx] / freeSum) * remainingPct;
          if (share < floors[idx]) {
            pcts[idx] = floors[idx];
            locked[idx] = true;
            remainingPct -= floors[idx];
            changed = true;
            break;
          }
        }
      }
      const freeIndices = demands.map((_v, idx) => idx).filter(idx => !locked[idx]);
      const freeSum = freeIndices.reduce((sum, idx) => sum + demands[idx], 0) || 1;
      freeIndices.forEach(idx => {
        pcts[idx] = (demands[idx] / freeSum) * remainingPct;
      });
      const rounded = pcts.map(value => Math.round(value));
      const diff = 100 - rounded.reduce((sum, value) => sum + value, 0);
      if (diff !== 0) {
        const maxIdx = freeIndices.reduce((best, idx) => rounded[idx] > rounded[best] ? idx : best);
        rounded[maxIdx] += diff;
      }
      return rounded;
    }

    function formatTableCell(rawCell) {
      return inlineFormat(escapeHtml(rawCell.trim())).replace(/&lt;br\s*\/?&gt;/gi, '<br>');
    }

    function statusTableGroups(header, rows) {
      if (header.length !== 3 || !/^(状态|调整状态)$/.test(header[2]) || rows.length < 4) return null;
      const groups = new Map();
      let previous = '';
      for (const row of rows) {
        if (row.length !== 3 || !row[0]) return null;
        const status = row[2].replace(/^\*\*([一-鿿]{1,6})\*\*$/, '$1');
        if (!/^[一-鿿]{1,6}$/.test(status)) return null;
        if (status !== previous) {
          // Never reorder interleaved statuses or create a heading for every row.
          if (groups.has(status) || groups.size === 4) return null;
          groups.set(status, []);
          previous = status;
        }
        groups.get(status).push(row.slice(0, 2));
      }
      return groups.size * 2 <= rows.length ? groups : null;
    }

    function parseTable(block, attributes) {
      const lines = block.trim().split('\n');
      if (lines.length < 2) return null;
      const rawRows = lines
        .map(line => line.trim())
        .filter(Boolean)
        .map(line => line.replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim()));
      const delimiters = rawRows[1];
      if (!delimiters.length || !delimiters.every(cell => /^:?-{3,}:?$/.test(cell))) return null;
      const alignments = delimiters.map(cell => {
        if (cell.startsWith(':') && cell.endsWith(':')) return 'center';
        if (cell.endsWith(':')) return 'right';
        return 'left';
      });
      const rawHeader = rawRows[0];
      const rawBody = rawRows.slice(2);
      const groups = delimiters.length === 3 && statusTableGroups(rawHeader, rawBody);
      const header = groups ? rawHeader.slice(0, 2) : rawHeader;
      // Measure once across all groups so corresponding columns stay aligned.
      const colWidths = computeTableColumnWidths(header, rawBody);
      const colgroup = colWidths
        ? `<colgroup>${colWidths.map(w => `<col style="width:${w}%;" />`).join('')}</colgroup>`
        : '';
      const renderCells = (row, tag) => row.map((cell, idx) => {
        const align = alignments[idx] || 'left';
        const widthAttr = colWidths && colWidths[idx] ? ` data-col-width="${colWidths[idx]}%"` : '';
        const widthStyle = colWidths && colWidths[idx] ? `width:${colWidths[idx]}%;` : '';
        let style = '';
        if (groups) {
          const face = tag === 'th' ? 'background:#f0f5f4;color:#4c6260;font-weight:600;font-size:13px;'
            : 'border-bottom:1px solid #e3eae8;font-size:14px;' + (idx ? 'color:#273331;' : 'color:#087e68;font-weight:600;');
          style = `box-sizing:border-box;line-height:1.55;padding:9px 3px;overflow-wrap:anywhere;${face}`;
        }
        return `<${tag} data-align="${align}"${widthAttr} style="${style}${widthStyle}text-align:${align};vertical-align:middle;">${formatTableCell(cell)}</${tag}>`;
      }).join('');
      const table = (rows, attrs) => `<table ${attrs}>${colgroup}<thead><tr>${renderCells(header, 'th')}</tr></thead><tbody>${rows.map(r => `<tr>${renderCells(r, 'td')}</tr>`).join('')}</tbody></table>`;
      if (!groups) return table(rawBody, attributes);
      const unit = /^(公司|企业)(名称|简称)?$/.test(header[0]) ? '家' : '项';
      const sections = Array.from(groups, ([status, rows]) => {
        const title = `<p style="font-size:17px;font-weight:700;line-height:1.3;color:#087e68;border-left:4px solid #087e68;padding-left:9px;margin:24px 0 12px">${escapeHtml(status)} · ${rows.length} ${unit}</p>`;
        return title + table(rows, 'style="width:100%;border-collapse:collapse;table-layout:fixed;margin:0;border:0;letter-spacing:0"');
      });
      return `<div ${attributes} data-status-list>${sections.join('')}</div>`;
    }

    function blockquoteToHtml(block, attributes) {
      const lines = block.split('\n').map(line => line.replace(/^>\s?/, '').trim());
      const content = lines.map(line => inlineFormat(escapeHtml(line))).join('<br>');
      return `<blockquote ${attributes} data-preview-editable="true"><p>${content}</p></blockquote>`;
    }

    function markdownToHtml(md) {
      const { blocks } = getMarkdownBlocks(md);
      let html = '';

      for (const [blockIndex, source] of blocks.entries()) {
        const rawBlock = source.text;
        const block = rawBlock.trim();
        if (!block) continue;
        const attributes = previewBlockAttributes(source, blockIndex);

        const tableHtml = parseTable(block, attributes);
        if (tableHtml) {
          html += tableHtml;
          continue;
        }

        if (/^```/.test(block)) {
          const code = block.replace(/^```[a-zA-Z0-9_-]*\n?/, '').replace(/```$/, '');
          html += `<pre ${attributes}><code>${escapeHtml(code)}</code></pre>`;
          continue;
        }

        if (/^---+$/.test(block)) {
          html += `<hr ${attributes} />`;
          continue;
        }

        if (/^>/.test(block)) {
          html += blockquoteToHtml(block, attributes);
          continue;
        }

        if (/^#{1,6}\s/.test(block)) {
          const level = block.match(/^#+/)[0].length;
          const text = block.replace(/^#{1,6}\s+/, '');
          html += `<h${level} ${attributes} data-preview-editable="true">${inlineFormat(escapeHtml(text))}</h${level}>`;
          continue;
        }

        if (/^(-|\*|\+)\s+/m.test(block) && block.split('\n').every(line => /^(-|\*|\+)\s+/.test(line.trim()))) {
          const items = block.split('\n').map(line => line.replace(/^(-|\*|\+)\s+/, '').trim()).map(item => `<li>${inlineFormat(escapeHtml(item))}</li>`).join('');
          html += `<ul ${attributes} data-preview-editable="true">${items}</ul>`;
          continue;
        }

        if (/^\d+\.\s+/m.test(block) && block.split('\n').every(line => /^\d+\.\s+/.test(line.trim()))) {
          const items = block.split('\n').map(line => line.replace(/^\d+\.\s+/, '').trim()).map(item => `<li>${inlineFormat(escapeHtml(item))}</li>`).join('');
          html += `<ol ${attributes} data-preview-editable="true">${items}</ol>`;
          continue;
        }

        const paragraph = block.split('\n').map(line => inlineFormat(escapeHtml(line.trim()))).join('<br>');
        html += `<p ${attributes} data-preview-editable="true">${paragraph}</p>`;
      }

      return html;
    }

