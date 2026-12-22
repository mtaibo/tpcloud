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
    for (const a of accounts) {
      const li = document.createElement('li')
      li.textContent = a.email
      const tag = document.createElement('span'); tag.className = 'secondary'; tag.textContent = a.admin ? 'Admin' : ''
      li.append(tag); list.append(li)
    }
    document.getElementById('admin').hidden = false
  }
}
main()
