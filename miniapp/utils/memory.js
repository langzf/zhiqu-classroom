const { request } = require('./request');

function memoryRequest(method = 'GET', suffix = '', data) {
  return request({ url: '/app/tutor/memory' + suffix, method, data });
}

function memoryView(state, selected) {
  if (!state || !state.available) return { memory: null, memoryRows: [], subjects: [] };
  const subjects = Object.keys(state.subjects).map(id => ({
    id, name: state.subjects[id],
    label: state.subjects[id] + (state.items.some(m => m.subject === id) ? ' · 已记住' : '')
  }));
  const subject = subjects.find(s => s.id === selected) || subjects[0];
  const memoryRows = Object.keys(state.fields).map(key => {
    const field = state.fields[key];
    const item = state.items.find(m => m.subject === subject.id && m.key === key);
    const values = Object.keys(field.options);
    const date = item && new Date(item.expires_at);
    return {
      key, label: field.label, days: field.days, item: item || null,
      expiry: date ? [date.getFullYear(), date.getMonth() + 1, date.getDate()].join('/') : '',
      values, names: values.map(v => field.options[v]), selected: item ? values.indexOf(item.value) : 0,
      valueLabel: item ? field.options[item.value] : '未设置'
    };
  }).filter(row => state.enabled || row.item);
  return { memory: state, memoryRows, subjects, memorySubject: subject, subjectIndex: subjects.indexOf(subject) };
}

module.exports = { memoryRequest, memoryView };
