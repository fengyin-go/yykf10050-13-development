import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import BatchReviewView from '@/views/BatchReviewView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/batch', name: 'batch-review', component: BatchReviewView },
    {
      path: '/batch-ledger',
      name: 'batch-ledger',
      component: WorkbenchView,
      props: { moduleKey: 'batch' },
    },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
