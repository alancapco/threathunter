import {useEffect,useRef} from 'react';
import cytoscape from 'cytoscape';
import * as echarts from 'echarts/core';
import {BarChart} from 'echarts/charts';
import {GridComponent,TooltipComponent} from 'echarts/components';
import {CanvasRenderer} from 'echarts/renderers';
import type {EvidenceRef,GraphResult,Timeline} from './api';
echarts.use([BarChart,GridComponent,TooltipComponent,CanvasRenderer]);
export function EntityGraph({data,dark,onSelect}:{data:GraphResult;dark:boolean;onSelect:(label:string,refs:EvidenceRef[])=>void}){
 const root=useRef<HTMLDivElement>(null);
 useEffect(()=>{if(!root.current||!data.nodes.length)return;const color=dark?'#fafafa':'#1a1a1a';const cy=cytoscape({container:root.current,elements:[...data.nodes.map(n=>({data:{id:n.entity_id,label:n.display_name??n.external_id}})),...data.edges.map((e,i)=>({data:{id:e.relation_id??`edge-${i}`,source:e.source_entity,target:e.target_entity,label:e.relation_type??e.assertion_type??'Relation',assertion:e.assertion_type,refs:e.evidence_refs??[]}}))],style:[{selector:'node',style:{'background-color':dark?'#d4d4d4':'#343434',label:'data(label)',color,'font-size':11,'text-valign':'bottom','text-margin-y':9,width:24,height:24}},{selector:'edge',style:{width:1.5,'line-color':dark?'#666':'#aaa','target-arrow-color':dark?'#666':'#aaa','target-arrow-shape':'triangle','curve-style':'bezier',label:'data(label)','font-size':9,color,'text-background-color':dark?'#0a0a0a':'#fff','text-background-opacity':0.9,'text-background-padding':'3px'}},{selector:'edge[assertion = "hypothesis"]',style:{'line-style':'dashed'}},{selector:':selected',style:{'border-width':3,'border-color':color,'line-color':color}}],layout:{name:'cose',animate:false,randomize:false},minZoom:0.4,maxZoom:2,wheelSensitivity:0.2});cy.on('tap','edge',e=>onSelect(e.target.data('label'),e.target.data('refs')));cy.on('tap','node',e=>onSelect(e.target.data('label'),e.target.connectedEdges().toArray().flatMap((x:cytoscape.EdgeSingular)=>x.data('refs')??[])));const observer=new ResizeObserver(()=>cy.resize());observer.observe(root.current);return()=>{observer.disconnect();cy.destroy()}},[data,dark,onSelect]);
 return <div className="graph" ref={root} aria-label="Entity relationship graph. Use the relationship list below for keyboard navigation." role="img"/>;
}
export function ActivityChart({data,dark,onSelect}:{data:Timeline;dark:boolean;onSelect:(start:string)=>void}){
 const root=useRef<HTMLDivElement>(null);
 useEffect(()=>{if(!root.current||!data.buckets.length)return;const chart=echarts.init(root.current);chart.setOption({animation:false,grid:{left:42,right:16,top:16,bottom:35},tooltip:{trigger:'axis'},xAxis:{type:'category',data:data.buckets.map(b=>b.start),axisLabel:{color:dark?'#a3a3a3':'#666',formatter:(v:string)=>v.slice(11,16)},axisLine:{lineStyle:{color:dark?'#404040':'#ddd'}}},yAxis:{type:'value',minInterval:1,axisLabel:{color:dark?'#a3a3a3':'#666'},splitLine:{lineStyle:{color:dark?'#262626':'#eee'}}},series:[{name:'Persisted events',type:'bar',barMaxWidth:24,itemStyle:{color:dark?'#d4d4d4':'#404040',borderRadius:[3,3,0,0]},data:data.buckets.map(b=>b.count)}]});chart.on('click',p=>onSelect(data.buckets[p.dataIndex]?.start));const observer=new ResizeObserver(()=>chart.resize());observer.observe(root.current);return()=>{observer.disconnect();chart.dispose()}},[data,dark,onSelect]);
 return <div ref={root} className="chart" role="img" aria-label="Event counts by UTC bucket. The bucket buttons below provide the same data."/>;
}
