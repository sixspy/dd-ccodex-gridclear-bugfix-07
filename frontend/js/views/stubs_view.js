export const stubsView = `
<section class="view stubs" v-if="tab===8">
  <header class="view-head"><h2>外部桥接空桩</h2><p class="muted">SCADA 表计与 CIM 拓扑尚未接入</p></header>
  <div class="stub-panels">
    <article class="stub-card">
      <h3>SCADA 表计桥</h3>
      <p>拉取现场表计数据将用于偏差校核，当前返回 501。</p>
      <button class="btn" v-if="canDispatch" @click="tryScada">试拉表计</button>
      <p class="err" v-if="stubErr">{{ stubErr }}</p>
    </article>
    <article class="stub-card">
      <h3>CIM 拓扑桥</h3>
      <p>电网节点与断面阻塞模型同步留空，查询返回 501。</p>
      <button class="btn" v-if="canDispatch" @click="tryCim">查询拓扑</button>
    </article>
  </div>
  <h3>表计遥测接通灯（scada_meter_bridge）</h3>
  <p class="muted">抖动时偏差考核只许插值影子草稿；当日接通稳定后才放行升正与实测入账。</p>
  <table class="data-table">
    <thead><tr><th>时段</th><th>交易日</th><th>接通灯</th><th>稳定日</th><th>观测时间</th><th v-if="canDispatch">操作</th></tr></thead>
    <tbody>
      <tr v-for="l in meterLinks" :key="l.period_id">
        <td>{{ l.period_code }}</td>
        <td>{{ l.trade_date }}</td>
        <td><span class="pill" :class="l.link_state==='stable' ? 'formal' : (l.link_state==='jitter' ? 'locked' : '')">{{ l.link_state }}</span></td>
        <td>{{ l.stable_date || '—' }}</td>
        <td>{{ l.observed_at || '—' }}</td>
        <td v-if="canDispatch">
          <button class="btn ghost" @click="markMeterLink(l.period_id, 'stable')">标记接通稳定</button>
          <button class="btn ghost" @click="markMeterLink(l.period_id, 'jitter')">标记抖动</button>
        </td>
      </tr>
    </tbody>
  </table>
</section>`;
