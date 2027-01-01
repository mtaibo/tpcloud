// TPCloud's own bar. It comes from the server too: without it the page still works, only barer.
import('/ui/bar.js').then(({ mount }) => mount(document.getElementById('bar'), { active: '/hello/' })).catch(() => {})

// Relative URLs: the page lives at /hello/, its API at /hello/api.
const row = (list, name, value) => {
  const div = document.createElement('div')
  const dt = document.createElement('dt'); dt.textContent = name
  const dd = document.createElement('dd'); dd.textContent = value
  div.append(dt, dd); list.append(div)
}

async function main() {
  const me = await (await fetch('api/whoami')).json()
  document.getElementById('greeting').textContent = `${me.greeting}, ${me.user || 'there'}`
  const facts = document.getElementById('facts')
  row(facts, 'Account id', me.user_id)
  row(facts, 'Admin', me.admin ? 'Yes' : 'No')
  row(facts, 'Storage', me.storage)
  row(facts, 'Setup ran', me.setup ? `${me.setup.ran_at} (${me.setup.accounts} accounts)` : 'Not yet')
  if (me.admin) {
    const { accounts } = await (await fetch('api/admin/accounts')).json()
    const list = document.getElementById('accounts')
    for (const a of accounts) row(list, a.email, a.admin ? 'Admin' : '')
    document.getElementById('admin').hidden = false
  }
}
main()
