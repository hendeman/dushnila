const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(
  path.resolve(__dirname, '../../skinali/pict/static/skinali/js/pagination-jump.js'),
  'utf8',
);

function renderJump(lastPage, pageUrl = '?page=') {
  const handlers = {};
  const destinations = [];
  const input = {
    value: '',
    addEventListener(type, handler) { handlers[type] = handler; },
  };
  const button = { disabled: false };
  const form = {
    elements: { page: input },
    dataset: { lastPage: String(lastPage), pageUrl },
    hidden: true,
    querySelector: selector => selector === 'button[type="submit"]' ? button : null,
    addEventListener(type, handler) { handlers[type] = handler; },
  };
  vm.runInNewContext(source, {
    URL,
    document: { querySelectorAll: () => [form] },
    window: {
      addEventListener(type, handler) { handlers[type] = handler; },
      location: {
        href: 'https://example.test/skinali/cvety/?page=1',
        assign: url => destinations.push(new URL(url)),
      },
    },
  });
  const submit = () => handlers.submit({ preventDefault() {} });
  return { form, input, button, handlers, destinations, submit };
}

test('only digits remain after typing or pasting', () => {
  const { form, input, handlers } = renderJump(31);
  assert.equal(form.hidden, false);
  input.value = 'стр. 1 + 2.а';
  handlers.input();
  assert.equal(input.value, '12');
});

test('the jump button requires a number and updates after history restoration', () => {
  const { input, button, handlers, destinations, submit } = renderJump(7);
  assert.equal(button.disabled, true);
  input.value = '2';
  handlers.input();
  assert.equal(button.disabled, false);
  input.value = '  ';
  handlers.input();
  assert.equal(button.disabled, true);
  submit();
  assert.deepEqual(destinations, []);
  input.value = '2';
  handlers.pageshow();
  assert.equal(button.disabled, false);
});

test('typing outside the page range substitutes the nearest limit', () => {
  const { input, handlers } = renderJump(7);
  for (const [value, expected] of [['0', '1'], ['8', '7'], ['99999999999999999999', '7']]) {
    input.value = value;
    handlers.input();
    assert.equal(input.value, expected);
  }
});

test('submitting outside the range uses its limit and keeps filters and the anchor', () => {
  const { input, destinations, submit } = renderJump(
    31,
    '?page=&color=pink&color=red#catalog-gallery',
  );
  for (const value of ['0', '32']) {
    input.value = value;
    submit();
  }
  assert.deepEqual(destinations.map(url => url.searchParams.get('page')), ['1', '31']);
  for (const url of destinations) {
    assert.equal(url.pathname, '/skinali/cvety/');
    assert.deepEqual(url.searchParams.getAll('color'), ['pink', 'red']);
    assert.equal(url.hash, '#catalog-gallery');
  }
});
