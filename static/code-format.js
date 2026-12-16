// Only single-backtick spans and explicitly fenced blocks. Never parse raw HTML.
function parseQuestionCode(source) {
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  const parts = [];
  function prose(text) {
    let start = 0;
    for (const match of text.matchAll(/(?<!`)`([^`\n]+)`(?!`)/g)) {
      if (match.index > start) parts.push({text: text.slice(start, match.index)});
      parts.push({inline: true, text: match[1]});
      start = match.index + match[0].length;
    }
    if (start < text.length) parts.push({text: text.slice(start)});
  }
  let start = 0;
  for (let i = 0; i < lines.length; i++) {
    const fence = lines[i].match(/^ {0,3}```[ \t]*([\w+#.-]*)[ \t]*$/);
    if (!fence) continue;
    let end = i + 1;
    while (end < lines.length && !/^ {0,3}```[ \t]*$/.test(lines[end])) end++;
    if (end === lines.length) break;
    prose(lines.slice(start, i).join('\n'));
    parts.push({language: fence[1].toLowerCase() || 'text', text: lines.slice(i + 1, end).join('\n')});
    start = end + 1;
    i = end;
  }
  prose(lines.slice(start).join('\n'));
  return parts;
}

if (typeof module !== 'undefined') module.exports = parseQuestionCode;
