const test = require('node:test');
const assert = require('node:assert/strict');
const parse = require('../static/code-format.js');

test('ordinary questions, unmatched markers and raw HTML stay text', () => {
  for (const text of ['SELECT * FROM t', 'a < b && x > y', '<script>alert(1)</script>', '```java\nint a;', '单个 `', '``unmarked``']) {
    assert.deepEqual(parse(text), [{text}]);
  }
});

test('manual spans and fences preserve whitespace, backticks and language', () => {
  assert.deepEqual(parse('看 `List<T>`：\r\n```JAVA\r\n  int a; // `x`\r\n```\r\n结束'), [
    {text:'看 '}, {inline:true,text:'List<T>'}, {text:'：'}, {language:'java',text:'  int a; // `x`'}, {text:'结束'}
  ]);
  assert.deepEqual(parse('```\nif (x) {}\n```\n```sql\nSELECT 1\n```'), [
    {language:'text',text:'if (x) {}'}, {language:'sql',text:'SELECT 1'}
  ]);
});
