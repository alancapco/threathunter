import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
export default defineConfig({ plugins: [react()], build:{rollupOptions:{output:{manualChunks(id){if(id.includes('/node_modules/cytoscape/'))return 'entity-graph';if(id.includes('/node_modules/echarts/')||id.includes('/node_modules/zrender/'))return 'activity-charts'}}}}, server: {host:'127.0.0.1',port:5178,strictPort:true,proxy:{'/api':'http://127.0.0.1:8088','/health':'http://127.0.0.1:8088'}}, test:{environment:'jsdom',setupFiles:['./src/test-setup.ts'],clearMocks:true} });
