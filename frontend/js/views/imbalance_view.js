export const imbalanceView = `
<section class="view imbalance" v-if="tab===4">
  <header class="view-head"><h2>偏差考核</h2><p class="muted">遥测抖动时插值只留影子草稿，接通稳定后方可升正；插值禁冒充实测</p></header>
  <form class="inline-form" v-if="canDispatch" @submit.prevent="assessFormal">
    <select v-model.number="imbForm.period_id"><option v-for="p in periods" :key="p.id" :value="p.id">{{p.period_code}}</option></select>
    <input v-model.number="imbForm.assessed_mwh" type="number" step="0.01" placeholder="偏差电量"/>
    <input v-model.number="imbForm.penalty_yuan" type="number" step="0.01" placeholder="考核金额"/>
    <button class="btn warn">正式考核入账（实测）</button>
  </form>
  <form class="inline-form" v-if="canDispatch" @submit.prevent="requestInterp">
    <select v-model.number="interpForm.period_id"><option v-for="p in periods" :key="p.id" :value="p.id">{{p.period_code}}</option></select>
    <input v-model.number="interpForm.assessed_mwh" type="number" step="0.01" placeholder="插值电量"/>
    <input v-model.number="interpForm.penalty_yuan" type="number" step="0.01" placeholder="考核金额"/>
    <input v-model="interpForm.source_curve" placeholder="来源曲线（如昨日曲线）"/>
    <button class="btn">插值请求入影子草稿</button>
  </form>
  <table class="data-table">
    <thead><tr><th>时段</th><th>值源</th><th>偏差MWh</th><th>金额</th><th>性质</th><th>考核日</th><th>时间</th></tr></thead>
    <tbody>
      <tr v-for="a in imbalanceRows" :key="a.id">
        <td>{{ a.period_code }}</td>
        <td><span class="pill" :class="a.value_source === '实测' ? 'formal' : 'draft'">{{ a.value_source }}</span></td>
        <td class="num">{{ a.assessed_mwh }}</td>
        <td class="num">{{ a.penalty_yuan }}</td>
        <td>{{ a.assessment_kind }}</td>
        <td>{{ a.assess_date || '—' }}</td>
        <td>{{ a.created_at }}</td>
      </tr>
    </tbody>
  </table>
  <h3>插值影子草稿（待接通稳定升正，禁冒充实测）</h3>
  <table class="data-table stripe">
    <thead><tr><th>时段</th><th>值源</th><th>偏差MWh</th><th>金额</th><th>来源曲线</th><th>草稿状态</th><th>时间</th><th v-if="canDispatch">操作</th></tr></thead>
    <tbody>
      <tr v-for="d in interpDrafts" :key="d.id">
        <td>{{ d.period_code }}</td>
        <td><span class="pill draft">{{ d.value_source }}</span></td>
        <td class="num">{{ d.assessed_mwh }}</td>
        <td class="num">{{ d.penalty_yuan }}</td>
        <td>{{ d.source_curve }}</td>
        <td>{{ d.draft_status }}</td>
        <td>{{ d.created_at }}</td>
        <td v-if="canDispatch">
          <button class="btn ghost" v-if="d.draft_status==='pending'" @click="mergeInterp(d.period_id)">接通稳定升正</button>
        </td>
      </tr>
    </tbody>
  </table>
</section>`;
