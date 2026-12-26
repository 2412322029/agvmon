<template>
  <div class="setting-page" :style="{ '--accent': accentColor || '#18a058' }">

    <header class="page-head">
      <div class="page-head-text">
        <h1 class="page-title">设置</h1>
        <p class="page-subtitle">管理本机偏好、界面外观与服务端运行参数</p>
      </div>
      <span class="env-pill" :class="canEdit ? 'is-local' : 'is-remote'">
        <span class="env-dot" />
        {{ canEdit ? (isLoopbackClient ? '本机 · 可编辑' : '白名单 · 可编辑') : '远程访问 · 只读' }}
      </span>
    </header>

    <!-- ── 客户端设置 ── -->
    <section class="panel">
      <header class="panel-head">
        <span class="panel-icon"><n-icon :component="LaptopOutline" /></span>
        <div class="panel-heading">
          <h2>客户端</h2>
          <p>仅作用于当前客户端</p>
        </div>
      </header>

      <n-collapse class="client-collapse" arrow-placement="right" :default-expanded-names="[]">
        <n-collapse-item name="appearance">
          <template #header>
            <div class="client-group-head">
              <span class="client-group-title">外观与显示</span>
              <span class="client-group-desc">主题、背景与滚动效果</span>
            </div>
          </template>
          <div class="row-list">
            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">主题</span>
                <span class="row-desc">深色 / 浅色外观，仅保存在本机</span>
              </div>
              <div class="row-control">
                <n-radio-group :value="darkMode" size="small" @update:value="onThemeChange">
                  <n-radio-button :value="false">
                    <span class="seg-option"><n-icon :component="SunnyOutline" />亮色</span>
                  </n-radio-button>
                  <n-radio-button :value="true">
                    <span class="seg-option"><n-icon :component="MoonOutline" />暗色</span>
                  </n-radio-button>
                </n-radio-group>
              </div>
            </div>

            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">背景图片</span>
                <span class="row-desc">关闭不影响其他客户端</span>
              </div>
              <div class="row-control">
                <n-tooltip :disabled="bgExists" trigger="hover">
                  <template #trigger>
                    <span class="switch-wrap">
                      <n-switch v-model:value="hasCustomBg" size="small" :disabled="!bgExists" />
                    </span>
                  </template>
                  请先在下方「外观」中上传背景图片
                </n-tooltip>
              </div>
            </div>

            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">滚动小猫</span>
                <span class="row-desc">宽屏下滚动页面时，从右侧垂下的小猫回到顶部入口</span>
              </div>
              <div class="row-control">
                <n-switch :value="showScrollCat" size="small" @update:value="setShowScrollCat" />
              </div>
            </div>
          </div>
        </n-collapse-item>

        <n-collapse-item name="scan">
          <template #header>
            <div class="client-group-head">
              <span class="client-group-title">扫码</span>
              <span class="client-group-desc">识别方式与成功反馈</span>
            </div>
          </template>
          <div class="row-list">
            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">扫码识别方式</span>
                <span class="row-desc">默认「自动」：优先使用本机识别，只有前端引擎不可用时才改用后端</span>
              </div>
              <div class="row-control">
                <n-radio-group :value="scanEngine" size="small" @update:value="setScanEngine">
                  <n-radio-button value="auto">自动</n-radio-button>
                  <n-radio-button value="frontend">前端</n-radio-button>
                  <n-radio-button value="backend">后端</n-radio-button>
                </n-radio-group>
              </div>
            </div>

            <div class="scan-engine-note">
              <div class="scan-engine-line">
                <span class="scan-engine-name">自动（推荐）</span>
                <span>先在本机解码，速度快、画面不出本机；只有客户端不支持前端引擎（如 WebAssembly 不可用）时，才自动切换到后端。</span>
              </div>
              <div class="scan-engine-line">
                <span class="scan-engine-name">前端</span>
                <span>始终在本机解码，完全不请求后端；如果客户端不支持，会提示切换模式，不会自行上传。</span>
              </div>
              <div class="scan-engine-line">
                <span class="scan-engine-name">后端</span>
                <span>始终把相机画面发给服务器解码，适合低端设备或前端解不出的复杂地码；会持续占用局域网带宽。</span>
              </div>
            </div>

            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">扫码提示音</span>
                <span class="row-desc">识别成功时播放一声类似微信的「滴」</span>
              </div>
              <div class="row-control">
                <n-switch :value="scanSoundEnabled" size="small" @update:value="onScanSoundChange" />
              </div>
            </div>

            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">扫码震动</span>
                <span class="row-desc">识别成功时短震一下（设备支持时）</span>
              </div>
              <div class="row-control">
                <n-switch :value="scanVibrateEnabled" size="small" @update:value="onScanVibrateChange" />
              </div>
            </div>
          </div>
        </n-collapse-item>

        <n-collapse-item v-if="inAndroidShell" name="update">
          <template #header>
            <div class="client-group-head">
              <span class="client-group-title">客户端与更新</span>
              <span class="client-group-desc">切换服务器、检查前端与客户端更新</span>
            </div>
          </template>
          <div class="row-list">
            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">服务器地址</span>
                <span class="row-desc">切换监控服务器或修改 IP</span>
              </div>
              <div class="row-control">
                <n-button size="small" @click="switchServer">切换服务器</n-button>
              </div>
            </div>

            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">前端版本</span>
                <span class="row-desc">
                  {{ webVersionLabel ? 'v' + webVersionLabel : '内置网页包' }} · 从当前服务器更新
                </span>
              </div>
              <div class="row-control">
                <n-button
                  v-if="webCheckState === 'newer'"
                  size="small"
                  type="primary"
                  @click="applyWebUpdate"
                >
                  下载更新
                </n-button>
                <n-button
                  v-else
                  size="small"
                  :loading="webCheckState === 'checking' || webCheckState === 'downloading'"
                  :disabled="webCheckState === 'downloading'"
                  @click="checkWebUpdate"
                >
                  {{ webCheckState === 'downloading' ? '下载中…' : '检查更新' }}
                </n-button>
              </div>
            </div>
            <div v-if="webStatus" class="update-status-line" :class="{ 'is-error': webCheckState === 'error' }">
              {{ webStatus }}
            </div>

            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">客户端版本</span>
                <span class="row-desc">
                  {{ appVersionName ? 'v' + appVersionName : '—' }}<template v-if="appVersionCode"> ({{ appVersionCode }})</template> · APK 安装包
                </span>
              </div>
              <div class="row-control">
                <n-button
                  v-if="appCheckState === 'newer'"
                  size="small"
                  type="primary"
                  @click="applyAppUpdate"
                >
                  前往下载
                </n-button>
                <n-button
                  v-else
                  size="small"
                  :loading="appCheckState === 'checking' || appCheckState === 'downloading'"
                  :disabled="appCheckState === 'downloading'"
                  @click="checkAppUpdate"
                >
                  {{ appCheckState === 'downloading' ? '下载中…' : '检查更新' }}
                </n-button>
              </div>
            </div>
            <div v-if="appStatus" class="update-status-line" :class="{ 'is-error': appCheckState === 'error' }">
              {{ appStatus }}
            </div>
          </div>
        </n-collapse-item>

        <n-collapse-item name="system">
          <template #header>
            <div class="client-group-head">
              <span class="client-group-title">系统</span>
              <span class="client-group-desc">后台保活与时间校正</span>
            </div>
          </template>
          <div class="row-list">
            <div v-if="inAndroidShell" class="setting-row">
              <div class="row-text">
                <span class="row-title">后台保活</span>
                <span class="row-desc">允许忽略电池优化，减少后台监控被系统休眠</span>
              </div>
              <div class="row-control">
                <n-button size="small" @click="openBatterySettings">去设置</n-button>
              </div>
            </div>

            <div class="setting-row">
              <div class="row-text">
                <span class="row-title">时间偏移</span>
                <span class="row-desc">服务器时间 − 本地时间（秒）；服务器比本地快填正数，用于修正掉线时间判断</span>
              </div>
              <div class="row-control">
                <n-input-number v-model:value="timeOffsetSeconds" size="small" :step="1" class="time-offset-input"
                  @update:value="saveTimeOffset">
                  <template #suffix>秒</template>
                </n-input-number>
              </div>
            </div>
          </div>
        </n-collapse-item>
      </n-collapse>
    </section>

    <!-- ── 外观设置 ── -->
    <section class="panel">
      <header class="panel-head">
        <span class="panel-icon"><n-icon :component="ColorPaletteOutline" /></span>
        <div class="panel-heading">
          <h2>外观</h2>
          <p>背景图片、滤镜与强调色</p>
        </div>
        <div v-if="appearanceDirty" class="panel-actions">
          <n-button size="small" type="primary" :loading="bgSaving" @click="saveAppearance">保存外观</n-button>
        </div>
      </header>

      <div class="panel-body appearance-body">
        <div class="block">
          <div class="block-head">
            <span class="block-title">背景图片</span>
            <span v-if="bgDirty" class="dirty-chip">未保存</span>
            <span class="block-desc">图片保存在服务端，是否显示由上方开关控制</span>
          </div>

          <div class="bg-body">
            <div class="bg-left">
              <div class="bg-preview-wrap" @click="triggerFileInput">
                <img v-if="bgPreview || bgExists" :src="bgPreview || bgCurrentUrl" class="bg-preview" />
                <div v-else class="bg-empty">
                  <n-icon :component="ImageOutline" :size="24" />
                  <span>选择一张图片</span>
                </div>
                <span v-if="bgPreview" class="bg-status is-new">待保存</span>
                <span v-else-if="bgExists" class="bg-status">{{ hasCustomBg ? '已应用' : '已上传' }}</span>
                <span class="bg-hover-hint">{{ bgPreview || bgExists ? '点击更换图片' : '点击选择图片' }}</span>
              </div>
              <div class="bg-actions">
                <n-button size="small" secondary @click="triggerFileInput">
                  {{ bgPreview || bgExists ? '更换图片' : '选择图片' }}
                </n-button>
                <n-button v-if="bgExists" size="small" quaternary @click="resetBg">移除</n-button>
              </div>
              <input ref="fileInputRef" type="file" accept="image/*" style="display:none" @change="onBgFileChange" />
            </div>

            <div v-if="bgPreview || bgExists" class="bg-right">
              <div class="slider-row">
                <span class="slider-label">前景透明度</span>
                <n-slider v-model:value="bgBodyOpacity" :min="0.5" :max="1" :step="0.05" class="slider-flex"
                  @update:value="onBgSettingChange" />
                <span class="slider-val">{{ Math.round(bgBodyOpacity * 100) }}%</span>
              </div>
              <div class="slider-row">
                <span class="slider-label">滤镜效果</span>
                <n-select v-model:value="bgFilter" :options="filterOptions" size="small" class="filter-select"
                  @update:value="onBgSettingChange" />
                <template v-if="bgFilter !== 'none'">
                  <n-slider v-model:value="bgFilterStrength" :min="filterStrengthMin" :max="filterStrengthMax"
                    :step="filterStrengthStep" class="slider-flex" @update:value="onBgSettingChange" />
                  <span class="slider-val">{{ Math.round(bgFilterStrength) }}{{ filterStrengthUnit }}</span>
                </template>
              </div>
              <p class="block-note">滤镜与透明度会实时预览，点击右上角「保存外观」后写入服务端。</p>
            </div>

            <div v-else class="bg-right bg-right-empty">
              <span>支持 JPG / PNG / WebP，建议使用 16:9 的横图。</span>
            </div>
          </div>
        </div>

        <div class="block-divider" />

        <div class="block">
          <div class="block-head">
            <span class="block-title">强调色</span>
            <span v-if="accentDirty" class="dirty-chip">未保存</span>
            <span class="block-desc">用于按钮、开关与选中态</span>
            <n-button v-if="accentColor" text size="tiny" class="block-reset" @click="resetAccent">恢复默认</n-button>
          </div>

          <div class="accent-row">
            <button v-for="c in accentPresets" :key="c" class="accent-swatch" :class="{ active: accentColor === c }"
              :style="{ background: c, '--swatch': c, color: swatchCheckColor(c) }" :title="c" @click="onAccentPick(c)">
              <n-icon v-if="accentColor === c" :component="CheckmarkOutline" />
            </button>
            <label class="accent-custom" :class="{ active: isCustomAccent }" title="自定义颜色">
              <input type="color" :value="accentColor || '#18a058'" aria-label="自定义强调色"
                @input="onAccentChange($event.target.value)" />
            </label>
            <span v-if="accentColor" class="accent-hex">{{ accentColor }}</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ── 系统设置 ── -->
    <section class="panel">
      <header class="panel-head">
        <span class="panel-icon"><n-icon :component="SettingsOutline" /></span>
        <div class="panel-heading">
          <h2>系统设置</h2>
          <p>config.toml · 保存后需重启服务生效</p>
        </div>
        <div class="panel-actions">
          <span v-if="versionLabel || currentVersion" class="version-chip">v{{ versionLabel || currentVersion }}</span>
          <n-button size="small" secondary :loading="checkingUpdate" @click="handleCheckUpdate">
            <template #icon><n-icon :component="CloudDownloadOutline" /></template>
            {{ checkingUpdate ? '检查中…' : '检查更新' }}
          </n-button>
          <n-button size="small" secondary :loading="loading" @click="onReloadClick">
            <template #icon><n-icon :component="RefreshOutline" /></template>
            重新加载
          </n-button>
        </div>
      </header>

      <UpdateNotification class="config-update" />

      <div class="config-toolbar">
        <n-input v-model:value="searchQuery" size="small" clearable placeholder="搜索名称、key 或说明"
          class="config-search">
          <template #prefix><n-icon :component="SearchOutline" /></template>
        </n-input>
        <div class="toolbar-meta">
          <span v-if="loading && !totalCount">加载中…</span>
          <span v-else-if="isSearching">匹配 {{ filteredCount }} 项</span>
          <span v-else>共 {{ totalCount }} 项配置</span>
          <span v-if="changedCount" class="dirty-chip">{{ changedCount }} 项待保存</span>
        </div>
      </div>

      <div class="config-body">
        <div v-for="group in filteredGroups" :key="group.name" class="category">
          <div class="category-head">
            <span class="category-icon" :style="{ '--cat': categoryColor(group.name) }">
              <n-icon :component="categoryIcon(group.name)" />
            </span>
            <span class="category-title">{{ group.name }}</span>
            <span class="category-count">{{ group.subgroups.length }} 组 · {{ group.count }} 项</span>
          </div>

          <n-collapse class="sub-collapse" arrow-placement="right"
            :expanded-names="expandedSubNamesFor(group)"
            @update:expanded-names="(names) => onSubExpand(group, names)">
            <n-collapse-item v-for="sub in group.subgroups" :key="sub.name" :name="sub.name" class="sub-section">
              <template #header>
                <div class="sub-header">
                  <div class="sub-heading">
                    <span class="sub-dot" :style="{ background: categoryColor(group.name) }" />
                    <span class="sub-title">{{ sub.name }}</span>
                    <span class="sub-count">{{ sub.fields.length }}</span>
                  </div>
                  <span v-if="sub.desc" class="sub-desc">{{ sub.desc }}</span>
                </div>
              </template>

              <div class="sub-fields">
                <div v-for="field in sub.fields" :key="field.key" class="field-block"
                  :class="{
                    'is-modified': isFieldModified(field.key),
                    'is-stacked': field.type === 'list' || field.type === 'object',
                  }">
                  <div class="field-meta">
                    <div class="field-title">
                      <span class="field-label">{{ field.meta.label }}</span>
                      <span v-if="isFieldModified(field.key)" class="modified-badge">未保存</span>
                    </div>
                    <div v-if="field.meta.desc" class="field-desc">{{ field.meta.desc }}</div>
                    <div class="field-foot">
                      <code class="field-key">{{ field.key }}</code>
                      <span v-if="field.meta.hint" class="field-hint">{{ field.meta.hint }}</span>
                    </div>
                  </div>

                  <div class="field-control">
                    <!-- 布尔 -->
                    <n-switch v-if="field.type === 'bool'" v-model:value="editData[field.key]" size="small"
                      :disabled="!canEdit">
                      <template #checked>on</template>
                      <template #unchecked>off</template>
                    </n-switch>

                    <!-- 整数 -->
                    <n-input-number v-else-if="field.type === 'int'" v-model:value="editData[field.key]" size="small"
                      :disabled="!canEdit" />

                    <!-- 浮点数 -->
                    <n-input-number v-else-if="field.type === 'float'" v-model:value="editData[field.key]" size="small"
                      :step="0.1" :disabled="!canEdit" />

                    <!-- 列表 -->
                    <div v-else-if="field.type === 'list'" class="list-editor">
                      <div v-for="(item, idx) in editData[field.key]" :key="idx" class="list-row">
                        <n-input v-if="field.itemType === 'str'" v-model:value="editData[field.key][idx]" size="small"
                          style="flex:1" :disabled="!canEdit" />
                        <n-input-number v-else-if="field.itemType === 'number'" v-model:value="editData[field.key][idx]"
                          size="small" style="flex:1" :disabled="!canEdit" />
                        <n-input v-else v-model:value="editData[field.key][idx]" size="small" style="flex:1"
                          :disabled="!canEdit" />
                        <n-button v-if="canEdit" size="tiny" circle secondary
                          @click="removeListItem(field.key, idx)" :disabled="editData[field.key].length <= 1">
                          <template #icon><n-icon><RemoveOutline /></n-icon></template>
                        </n-button>
                      </div>
                      <n-button v-if="canEdit" size="tiny" dashed @click="addListItem(field.key, field.itemType)">
                        <template #icon><n-icon><AddOutline /></n-icon></template>
                        添加
                      </n-button>
                    </div>

                    <!-- 实时数据源 -->
                    <n-select v-else-if="field.key === 'realtime.source'" v-model:value="editData[field.key]"
                      :options="realtimeSourceOptions" size="small" :disabled="!canEdit" />

                    <!-- 字符串（本机/白名单明文可见；其他远程只读且后端不下发值） -->
                    <n-input v-else-if="field.type === 'str'" v-model:value="editData[field.key]" size="small"
                      :type="isSecretKey(field.key) && !canEdit ? 'password' : 'text'"
                      :placeholder="isSecretKey(field.key) ? secretPlaceholder(field.key) : ''"
                      :disabled="!canEdit" />

                    <!-- 对象 / 其他 → JSON textarea -->
                    <n-input v-else v-model:value="editData[field.key]" type="textarea" size="small"
                      :autosize="{ minRows: 2, maxRows: 4 }" style="font-family: monospace;" :disabled="!canEdit" />
                  </div>
                </div>
              </div>
            </n-collapse-item>
          </n-collapse>
        </div>

        <div v-if="!filteredGroups.length" class="empty-state">
          <template v-if="loading">
            <n-spin size="small" />
            <p>正在加载配置…</p>
          </template>
          <template v-else-if="isSearching">
            <n-icon :component="SearchOutline" :size="26" />
            <p>没有找到匹配「{{ searchQuery }}」的配置</p>
            <n-button text type="primary" size="small" @click="searchQuery = ''">清除搜索</n-button>
          </template>
          <template v-else>
            <p>暂无配置数据</p>
            <n-button text type="primary" size="small" @click="reloadConfig">重新加载</n-button>
          </template>
        </div>

        <div class="restart-strip">
          <div class="restart-info">
            <span class="restart-icon"><n-icon :component="PowerOutline" /></span>
            <div class="restart-text">
              <span class="restart-title">修改需重启服务后生效</span>
              <span class="restart-desc">重启期间页面会短暂断开，恢复后自动重新加载配置</span>
            </div>
          </div>
          <n-button size="small" type="warning" secondary :loading="restartPending" @click="confirmRestart">
            {{ restartPending ? '重启中…' : '重启服务' }}
          </n-button>
        </div>
        <div v-if="restartHint" class="restart-hint">{{ restartHint }}</div>
      </div>
    </section>

    <!-- 未保存变更悬浮条 -->
    <Transition name="save-bar-fade">
      <div v-if="changedCount" class="save-bar">
        <div class="save-info">
          <span class="save-dot" />
          <span><strong>{{ changedCount }}</strong> 项未保存</span>
          <button class="save-link" type="button" @click="previewChanges">查看变更</button>
        </div>
        <div class="save-actions">
          <n-button size="small" quaternary :disabled="saving" @click="discardChanges">放弃更改</n-button>
          <n-button size="small" type="primary" :loading="saving" @click="saveAllConfig">保存全部</n-button>
        </div>
      </div>
    </Transition>

    <!-- 确认变更模态框 -->
    <n-modal v-model:show="showChangesModal" preset="card" title="确认保存配置" class="changes-modal"
      style="max-width:560px">
      <p class="modal-sub">以下修改将写入 config.toml，重启服务后生效。</p>
      <div class="diff-list">
        <div v-for="change in changesData" :key="change.key" class="diff-row">
          <div class="diff-label">
            <span>{{ metaOf(change.key).label || change.key }}</span>
            <code>{{ change.key }}</code>
          </div>
          <div class="diff-values">
            <span class="old-val">{{ formatValue(change.old) }}</span>
            <n-icon :component="ArrowForwardOutline" :size="14" />
            <span class="new-val">{{ formatValue(change.new) }}</span>
          </div>
        </div>
      </div>
      <template #footer>
        <div class="modal-footer">
          <n-button size="small" @click="cancelSave">取消</n-button>
          <n-button size="small" type="primary" :loading="saving" @click="confirmSave">确认保存</n-button>
        </div>
      </template>
    </n-modal>
  </div>
</template>

<script setup>
import { CloudServerOutlined, LinkOutlined, ToolOutlined } from '@vicons/antd'
import {
  AddOutline, ArrowForwardOutline, CheckmarkOutline, CloudDownloadOutline,
  ColorPaletteOutline, ImageOutline, LaptopOutline, MoonOutline, PowerOutline,
  RefreshOutline, RemoveOutline, SearchOutline, SettingsOutline, SunnyOutline,
} from '@vicons/ionicons5'
import {
  NButton, NCollapse, NCollapseItem, NIcon,
  NInput, NInputNumber, NModal, NRadioButton, NRadioGroup, NSelect, NSlider, NSpin, NSwitch, NTooltip,
  useDialog, useMessage
} from 'naive-ui'
import { computed, inject, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import UpdateNotification from '../components/UpdateNotification.vue'
import { applyBodyBg, resetBodyBg } from '../composables/bg'
import { playScanBeep, unlockScanAudio } from '../composables/scanAudio'
import { scanEngine, setScanEngine } from '../composables/scanEngine'
import {
  scanSoundEnabled, scanVibrateEnabled,
  setScanSoundEnabled, setScanVibrateEnabled, vibrateScan,
} from '../composables/scanFeedback'
import { useScrollCat } from '../composables/scrollCat'
import { useAccentColor } from '../composables/theme'
import { useTimeOffset } from '../composables/timeOffset'
import { useUpdate } from '../composables/useUpdate'
import { useBackendVersion } from '../composables/backendVersion'

const { currentVersion, checkForUpdates } = useUpdate()

const checkingUpdate = ref(false)
const { versionInfo, loadBackendVersion } = useBackendVersion()
const versionLabel = computed(() => versionInfo.value.version || '')

// 开启时立刻演示一次，方便确认手机的声音/震动是否正常
function onScanSoundChange(value) {
  setScanSoundEnabled(value)
  if (value) {
    unlockScanAudio()
    playScanBeep()
  }
}

function onScanVibrateChange(value) {
  setScanVibrateEnabled(value)
  if (value) vibrateScan(50)
}

async function handleCheckUpdate() {
  checkingUpdate.value = true
  try {
    await checkForUpdates()
  } finally {
    checkingUpdate.value = false
  }
}

const { accentColor, setAccent, resetAccent: resetAccentColor, loadFromServer, settings: bgSettings } = useAccentColor()
const { showScrollCat, setShowScrollCat } = useScrollCat()
const accentSaved = ref('')

const accentPresets = [
  '#18a058', '#2080f0', '#e04040', '#f0a020', '#8b5cf6',
  '#ec4899', '#14b8a6', '#6366f1', '#d946ef', '#0ea5e9',
]

const isCustomAccent = computed(() => !!accentColor.value && !accentPresets.includes(accentColor.value))

function onAccentPick(v) { setAccent(v) }
function onAccentChange(v) { setAccent(v) }
function resetAccent() { resetAccentColor() }

// 根据背景色亮度选择对勾颜色，保证浅色色块上也清晰可见
function swatchCheckColor(hex) {
  const m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex || '')
  if (!m) return '#fff'
  const [r, g, b] = [m[1], m[2], m[3]].map((v) => parseInt(v, 16) / 255)
  const luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
  return luminance > 0.62 ? '#111' : '#fff'
}

const message = useMessage()
const dialog = useDialog()

// ── 远程重启服务（/api/util/restart） ──
const restartPending = ref(false)
const restartHint = ref('')
let restartPollTimer = null

function confirmRestart() {
  dialog.warning({
    title: '重启服务',
    content: '确定要重启 AGVmon 服务吗？重启期间页面将短暂无法访问（约 10 秒左右），恢复后自动重新加载配置。',
    positiveText: '确认重启',
    negativeText: '取消',
    onPositiveClick: () => doRestart(),
  })
}

async function doRestart() {
  if (restartPending.value) return
  restartPending.value = true
  restartHint.value = '正在发送重启指令…'
  try {
    const resp = await fetch('/api/util/restart', { method: 'POST' })
    const data = await resp.json()
    if (data.status !== 'restarting') {
      restartPending.value = false
      restartHint.value = ''
      message.error(data.message || data.detail || '重启失败')
      return
    }
  } catch {
    // 服务可能已立即退出，视为重启已开始，继续等待恢复
  }
  restartHint.value = '服务重启中，等待恢复…'
  const startedAt = Date.now()
  restartPollTimer = setInterval(async () => {
    if (Date.now() - startedAt > 90000) {
      clearInterval(restartPollTimer)
      restartPending.value = false
      restartHint.value = ''
      message.error('等待超时：服务未在 90 秒内恢复，请检查服务端日志')
      return
    }
    try {
      const r = await fetch('/api/util/system', { cache: 'no-store' })
      if (r.ok) {
        clearInterval(restartPollTimer)
        restartPending.value = false
        restartHint.value = ''
        message.success('服务已重启')
        loadConfig() // 重启后重新拉取配置（展示文件中的持久值）
      }
    } catch { /* 重启中，继续等待 */ }
  }, 2000)
}

onUnmounted(() => clearInterval(restartPollTimer))

const loading = ref(true)
const saving = ref(false)
const showChangesModal = ref(false)
const changesData = ref([])
const editData = reactive({})
const originalData = ref({})
// 二级分类折叠状态：{ 一级分类名: [二级分类名, ...] }
const expandedSubNames = reactive({})
// 配置搜索
const searchQuery = ref('')

// ── 编辑权限 ──
// 是否可改由后端判定：本机，或来源 IP 在 config.toml [admin] allowed_hosts 中。
const isLoopbackClient = ['localhost', '127.0.0.1', '::1', '[::1]'].includes(window.location.hostname)
const canEdit = ref(false)

// 仅在原生 App 壳内显示“切换服务器”入口
const inAndroidShell = !!(
  window.AndroidShell &&
  (typeof window.AndroidShell.showServers === 'function' ||
    typeof window.AndroidShell.showLauncher === 'function')
)
function switchServer() {
  try {
    const open = window.AndroidShell.showServers || window.AndroidShell.showLauncher
    open.call(window.AndroidShell)
  } catch (e) { /* ignore */ }
}

function openBatterySettings() {
  try {
    window.AndroidShell.openBatterySettings()
  } catch (e) { /* ignore */ }
}

// ── 客户端 / 前端更新（仅安卓壳） ──
const webVersionLabel = ref('')
const appVersionName = ref('')
const appVersionCode = ref(0)
const webCheckState = ref('idle') // idle | checking | newer | latest | noupdate | downloading | error
const webStatus = ref('')
const webInfo = ref(null)
const appCheckState = ref('idle')
const appStatus = ref('')
const appInfo = ref(null)

function loadClientVersions() {
  if (!inAndroidShell) return
  try {
    webVersionLabel.value = window.AndroidShell.getWebVersion?.() || ''
    appVersionName.value = window.AndroidShell.getAppVersionName?.() || ''
    appVersionCode.value = Number(window.AndroidShell.getAppVersionCode?.()) || 0
  } catch (e) { /* ignore */ }
}

async function checkWebUpdate() {
  if (!inAndroidShell) return
  if (webCheckState.value === 'checking' || webCheckState.value === 'downloading') return
  webCheckState.value = 'checking'
  webStatus.value = ''
  try {
    const res = await fetch('/api/web/version.json', { cache: 'no-store' })
    if (res.status === 404) {
      webCheckState.value = 'noupdate'
      webStatus.value = '服务端未提供前端更新'
      return
    }
    if (!res.ok) throw new Error('HTTP ' + res.status)
    const info = await res.json()
    const current = window.AndroidShell.getWebVersion() || ''
    webVersionLabel.value = current
    if (info.version && info.version !== current) {
      webInfo.value = info
      webCheckState.value = 'newer'
      webStatus.value = '发现新前端 ' + info.version
    } else {
      webInfo.value = null
      webCheckState.value = 'latest'
      webStatus.value = '已是最新版本'
    }
  } catch (e) {
    webCheckState.value = 'error'
    webStatus.value = '检查失败：' + e.message
  }
}

function applyWebUpdate() {
  const info = webInfo.value
  if (!info) return
  const zip = info.zip || 'agvmon-web.zip'
  // 原生桥只接受绝对地址；相对路径补上当前页面的 origin（APK 里是本地回环地址，
  // 由 LocalServer 把 /api 转发到已连接服务器）
  const url = /^https?:\/\//i.test(zip)
    ? zip
    : new URL('/api/web/' + zip.replace(/^\/+/, ''), window.location.origin).href
  try {
    window.AndroidShell.applyWebUpdate(info.version, url, info.sha256 || '')
  } catch (e) {
    webCheckState.value = 'error'
    webStatus.value = '更新失败：' + e.message
    return
  }
  webCheckState.value = 'downloading'
  webStatus.value = '准备下载…'
  const timer = setInterval(() => {
    let status = ''
    try {
      status = window.AndroidShell.getUpdateStatus()
    } catch (e) {
      clearInterval(timer)
      return
    }
    if (status.indexOf('done:') === 0) {
      clearInterval(timer)
      webStatus.value = '更新完成，正在重新加载'
      setTimeout(() => window.location.reload(), 600)
    } else if (status.indexOf('error:') === 0) {
      clearInterval(timer)
      webCheckState.value = 'error'
      webStatus.value = '更新失败：' + status.slice(6)
    } else if (status.indexOf('downloading:') === 0) {
      webStatus.value = '正在下载前端 ' + status.slice(12)
    }
  }, 500)
}

function checkAppUpdate() {
  if (!inAndroidShell) return
  if (appCheckState.value === 'checking' || appCheckState.value === 'downloading') return
  appCheckState.value = 'checking'
  appStatus.value = '正在连接云端检查…'
  try {
    window.AndroidShell.checkApkUpdate()
  } catch (e) {
    appCheckState.value = 'error'
    appStatus.value = '检查失败：' + e.message
    return
  }
  let tries = 0
  const timer = setInterval(() => {
    tries += 1
    let status = ''
    try {
      status = window.AndroidShell.getApkCheckStatus()
    } catch (e) {
      clearInterval(timer)
      return
    }
    if (status === 'checking' && tries < 40) return
    clearInterval(timer)
    if (status === 'done') {
      let info = null
      try {
        info = JSON.parse(window.AndroidShell.getApkManifest() || '{}')
      } catch (e) {
        info = null
      }
      const remoteCode = Number((info && (info.version_code || info.versionCode)) || 0)
      const newer = remoteCode
        ? remoteCode > appVersionCode.value
        : !!(info && info.version && info.version > appVersionName.value)
      if (newer) {
        appInfo.value = info
        appCheckState.value = 'newer'
        appStatus.value = '发现新版本 ' + (info.version || remoteCode)
      } else {
        appInfo.value = null
        appCheckState.value = 'latest'
        appStatus.value = '已是最新版本'
      }
    } else if (status === 'none') {
      appCheckState.value = 'noupdate'
      appStatus.value = '云端暂无客户端版本'
    } else if (status === 'checking') {
      appCheckState.value = 'error'
      appStatus.value = '检查超时，请重试'
    } else {
      appCheckState.value = 'error'
      appStatus.value = '检查失败：' + String(status).replace(/^error:/, '')
    }
  }, 300)
}

function applyAppUpdate() {
  const info = appInfo.value
  if (!info) return
  let base = ''
  try {
    base = window.AndroidShell.getApkUpdateBase?.() || ''
  } catch (e) {
    base = ''
  }
  const name = info.url || info.apk || ''
  const url = /^https?:\/\//i.test(name)
    ? name
    : base.replace(/\/+$/, '') + '/agvmon/api/update/download/' + name
  const code = Number(info.version_code || info.versionCode || 0)
  try {
    window.AndroidShell.applyApkUpdate(code, url, info.sha256 || '')
  } catch (e) {
    appCheckState.value = 'error'
    appStatus.value = '更新失败：' + e.message
    return
  }
  appCheckState.value = 'downloading'
  appStatus.value = '准备下载…'
  const timer = setInterval(() => {
    let status = ''
    try {
      status = window.AndroidShell.getApkUpdateStatus()
    } catch (e) {
      clearInterval(timer)
      return
    }
    if (status.indexOf('downloading:') === 0) {
      appStatus.value = '正在下载客户端 ' + status.slice(12)
    } else if (status === 'ready') {
      clearInterval(timer)
      appCheckState.value = 'idle'
      appStatus.value = '安装程序已打开，请按提示完成安装'
      appInfo.value = null
    } else if (status === 'need_permission') {
      clearInterval(timer)
      appCheckState.value = 'error'
      appStatus.value = '请允许安装未知应用后重试'
    } else if (status.indexOf('error:') === 0) {
      clearInterval(timer)
      appCheckState.value = 'error'
      appStatus.value = '更新失败：' + status.slice(6)
    }
  }, 500)
}

// ── 主题 ──
const darkMode = inject('darkMode', ref(localStorage.getItem('dark_mode') === 'true'))
function saveDarkMode(v) { localStorage.setItem('dark_mode', v) }
function onThemeChange(v) {
  darkMode.value = v
  saveDarkMode(v)
}

// ── 客户端时间偏移（服务器时间 - 本地时间，秒） ──
const { timeOffsetSeconds, setTimeOffset } = useTimeOffset()
function saveTimeOffset(value) { setTimeOffset(value) }

// ── 自定义背景 ──
const bgPreview = ref('')
const bgFile = ref(null)
const fileInputRef = ref(null)
const hasCustomBg = ref(localStorage.getItem('has_custom_bg') === '1')
const bgExists = ref(false)  // whether server has a custom background image
const bgCacheKey = ref(Date.now())
const bgCurrentUrl = computed(() => '/api/util/background?' + bgCacheKey.value)
function refreshBgPreview() { bgCacheKey.value = Date.now() }
const bgBodyOpacity = ref(1)
const bgFilter = ref('none')
const bgFilterStrength = ref(0)
const bgSaving = ref(false)
const bgSettingsSaved = ref({ body_opacity: 1, filter: 'none', strength: 0 })

const FILTER_META = {
  blur: { min: 1, max: 20, step: 1, unit: 'px' },
  grayscale: { min: 10, max: 100, step: 5, unit: '%' },
  sepia: { min: 10, max: 100, step: 5, unit: '%' },
  brightness: { min: 10, max: 100, step: 5, unit: '%' },
  contrast: { min: 50, max: 200, step: 5, unit: '%' },
  saturate: { min: 0, max: 100, step: 5, unit: '%' },
}

const filterStrengthMin = computed(() => FILTER_META[bgFilter.value]?.min ?? 0)
const filterStrengthMax = computed(() => FILTER_META[bgFilter.value]?.max ?? 100)
const filterStrengthStep = computed(() => FILTER_META[bgFilter.value]?.step ?? 5)
const filterStrengthUnit = computed(() => FILTER_META[bgFilter.value]?.unit ?? '%')

const bgDirty = computed(() =>
  !!bgPreview.value
  || bgBodyOpacity.value !== bgSettingsSaved.value.body_opacity
  || bgFilter.value !== bgSettingsSaved.value.filter
  || bgFilterStrength.value !== bgSettingsSaved.value.strength,
)
const accentDirty = computed(() => accentColor.value !== accentSaved.value)
const appearanceDirty = computed(() => bgDirty.value || accentDirty.value)

function triggerFileInput() { fileInputRef.value?.click() }

const realtimeSourceOptions = [
  { label: 'EXMQ（RCS 4.x MQTT）', value: 'exmq' },
  { label: 'UDP 监控流（RCS$ 8990，无需 MQTT）', value: 'udp' },
  { label: 'ZeroMQ（仅兼容旧 RCS 3.x）', value: 'zeromq' },
]

const filterOptions = [
  { label: '无', value: 'none' },
  { label: '模糊', value: 'blur' },
  { label: '灰度', value: 'grayscale' },
  { label: '复古', value: 'sepia' },
  { label: '暗调', value: 'brightness' },
  { label: '高对比', value: 'contrast' },
  { label: '饱和', value: 'saturate' },
]

function onBgSettingChange() {
  if (hasCustomBg.value) applyBodyBg({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value })
}

function onBgFileChange(e) {
  const file = e.target.files?.[0]
  if (!file) return
  bgFile.value = file
  const reader = new FileReader()
  reader.onload = () => { bgPreview.value = reader.result }
  reader.readAsDataURL(file)
}

async function saveAppearance() {
  if (bgSaving.value) return
  bgSaving.value = true
  try {
    const uploadedNew = !!bgFile.value
    // 有新图片则上传
    if (uploadedNew) {
      const form = new FormData()
      form.append('file', bgFile.value)
      const res = await fetch('/api/util/background', { method: 'POST', body: form })
      if (!res.ok) { message.error('上传失败'); return }
      bgFile.value = null
      bgExists.value = true
    }
    // 保存背景参数与强调色
    const settingsRes = await fetch('/api/util/background/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        body_opacity: bgBodyOpacity.value,
        filter: bgFilter.value,
        strength: bgFilterStrength.value,
        accent_color: accentColor.value,
      }),
    })
    if (!settingsRes.ok) throw new Error('服务端返回 ' + settingsRes.status)
    bgPreview.value = ''
    refreshBgPreview()
    bgSettingsSaved.value = {
      body_opacity: bgBodyOpacity.value,
      filter: bgFilter.value,
      strength: bgFilterStrength.value,
    }
    bgSettings.value = { ...bgSettingsSaved.value, accent_color: accentColor.value }
    accentSaved.value = accentColor.value
    // 新上传的图片默认启用；仅改参数时沿用当前开关状态
    if (uploadedNew) hasCustomBg.value = true
    if (hasCustomBg.value) {
      applyBodyBg(
        { body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value },
        { bustCache: true },
      )
    }
    message.success('外观已保存')
  } catch (e) {
    message.error('保存失败: ' + e.message)
  } finally {
    bgSaving.value = false
  }
}
watch(hasCustomBg, (v) => {
  localStorage.setItem('has_custom_bg', v ? '1' : '0')
  if (v) {
    applyBodyBg({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value })
  } else {
    resetBodyBg()
  }
})
async function resetBg() {
  try {
    await fetch('/api/util/background', { method: 'DELETE' })
    // DELETE 会连同 bg-settings.json 一起删除，这里把已保存的强调色写回
    const res = await fetch('/api/util/background/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        body_opacity: 1,
        filter: 'none',
        strength: 0,
        accent_color: accentSaved.value,
      }),
    })
    if (!res.ok) throw new Error('服务端返回 ' + res.status)
    resetBodyBg()
    hasCustomBg.value = false
    bgExists.value = false
    bgPreview.value = ''
    bgFile.value = null
    bgBodyOpacity.value = 1
    bgFilter.value = 'none'
    bgFilterStrength.value = 0
    bgSettingsSaved.value = { body_opacity: 1, filter: 'none', strength: 0 }
    bgSettings.value = { ...bgSettingsSaved.value, accent_color: accentSaved.value }
    message.success('已恢复默认背景')
  } catch (e) {
    message.error('操作失败')
  }
}

// ── 字段元数据 ──────────────────────────────────────────────
const FIELD_META = {
  'log_level': { label: '日志级别', desc: 'Python logging 输出等级', hint: 'DEBUG / INFO / WARNING / ERROR' },
  'log_cache_idle_seconds': { label: '日志缓存空闲回收(秒)', desc: '日志分析相关请求空闲超过该秒数后，自动清空 RCD/EVT/SENS/HK/WPA 等解析缓存并归还工作集；设为 0 或负数可关闭自动回收', hint: '默认 180，建议 60 - 300' },
  'zmq_auto': { label: '实时数据自动启停', desc: '有 WebSocket 连接时自动启动当前配置的实时数据源，无连接超时后自动停止' },
  'zmq_auto_kill_timedelta': { label: '自动停止延迟', desc: '所有 WebSocket 断开后等待此分钟数，再终止实时数据进程' },
  'realtime.source': { label: '实时数据源', desc: 'EXMQ 走 MQTT；UDP 直接接收 RCS 监控流（封锁区/机器人状态，无需 MQTT 账号）；ZeroMQ 仅用于兼容旧 3.x 系统', hint: 'exmq / udp / zeromq' },
  'EXMQ.host': { label: 'EXMQ 地址', desc: 'EXMQ MQTT broker 的主机名或 IP。在 ops → 系统维护 → 服务运维 → 中间件服务 → EMQX 服务集群 处开启外部端口，再查看网络拓扑 tcp-default 的外部访问地址，填到这里', hint: 'ops 网络拓扑 tcp-default 的外部访问地址' },
  'EXMQ.port': { label: 'EXMQ 端口', desc: 'EXMQ MQTT broker 端口', hint: '与 tcp-default 外部访问地址的端口一致，默认 32106' },
  'EXMQ.username': { label: 'EXMQ 用户名', desc: 'MQTT 登录用户名' },
  'EXMQ.password': { label: 'EXMQ 密码', desc: 'MQTT 登录密码，本机明文可见，远程隐藏' },
  'EXMQ.topic': { label: 'EXMQ 订阅主题', desc: '机器人状态 topic 通配符', hint: 'pubmsg/amr/#' },

  'rcms.host': { label: 'RCS 4.x Portal 地址', desc: 'RCS 4.x 统一登录地址，如 https://host/portal/', hint: 'http(s)://host[:port]' },
  'rcms.wcs_rest_api': { label: 'WCS REST API', desc: '旧 WCS 仓储控制系统接口地址（扩展工具使用）', hint: 'http(s)://host:port' },
  'rcms.wcs_log_base': { label: 'WCS 日志服务', desc: '旧 WCS 日志查询服务地址（扩展工具使用）', hint: 'http(s)://host:port' },
  'rcms.map_code': { label: '默认地图代码', desc: '首页/地图监控默认加载的地图，如 BB' },
  'rcms.monitor_udp_enabled': { label: '封锁区 UDP 刷新', desc: 'EXMQ 实时数据不含封锁区。启用后可在「地图监控」页手动刷新封锁区：点击时通过 RCS 监控 UDP 采样一次并缓存；数据源选择 udp 时由常驻 UDP 源持续接收' },
  'rcms.monitor_udp_host': { label: 'UDP 监控服务地址', desc: '手动刷新封锁区时使用。留空时自动从 RCS「服务器」页解析所有地图对应 RCS 实例的业务 IP；填写后只使用该地址', hint: '可留空，如 192.168.6.24' },
  'rcms.monitor_udp_port': { label: 'UDP 监控服务端口', desc: '留空时使用 RCS 服务器配置的监控端口（pubMonitorMsgPort）；也可手工覆盖', hint: '可留空，默认 8990' },
  'rcms.username': { label: 'RCS 4.x 用户名', desc: '登录 RCS Portal 的账号' },
  'rcms.password': { label: 'RCS 4.x 密码', desc: '登录 RCS Portal 的密码，本机明文可见，远程隐藏' },
  'rcms.alarm_poll_interval': { label: '告警轮询间隔(秒)', desc: '后台轮询平台告警历史与关联状态的最小间隔，小于 1 时按 5 秒处理', hint: '默认 5' },
  'rcms.alarm_tip': { label: '告警提示', desc: '监控页面是否弹出告警提示', hint: '1 开启 / 0 关闭' },
  'rcms.alarm_clear_time': { label: '告警本地清理时长(分钟)', desc: '持续告警超过该分钟数未再收到更新时本地自动置为解除（AutoClear）；<= 0 按 30 分钟处理', hint: '默认 30' },
  'rcms.alarm_history_max_rows': { label: '平台告警历史拉取上限(行)', desc: '每轮每个模块从平台告警历史 alarmLog/page 最多拉取的行数', hint: '默认 100' },

  'redis.host': { label: 'Redis 地址', desc: 'Redis 服务器 IP 或主机名' },
  'redis.port': { label: 'Redis 端口', desc: 'Redis 服务器端口号', hint: '1-65535' },
  'redis.db': { label: 'Redis 数据库', desc: 'Redis 逻辑数据库编号', hint: '0-15' },

  'web.host': { label: '监听地址', desc: 'uvicorn 绑定的 IP 地址', hint: '0.0.0.0 所有网卡 / 127.0.0.1 仅本机' },
  'web.port': { label: 'Web 端口', desc: 'FastAPI 服务端口', hint: '1-65535' },
  'web.workers': { label: '工作进程数', desc: 'uvicorn worker 数量，超过一个会有多进程数据不一致问题', hint: '建议 1-4' },

  'agv.usernames': { label: 'AGV SSH 用户名', desc: 'SSH 连接 AGV 小车时依次尝试的用户名列表' },
  'agv.passwords': { label: 'AGV SSH 密码', desc: 'SSH 连接 AGV 小车时依次尝试的密码列表，本机明文可见，远程隐藏' },

  'agvlog.parser': { label: 'AGV 日志解析器', desc: '默认Python的解析实现、跨平台；exe: 备选实现，调用原 parsezlib_2_7_8.exe（仅 Windows 携带，Linux 包不含该文件且自动回退 Python 实现）', hint: 'python / exe' },

  'agv_control.username': { label: 'AGV 控制用户名', desc: '「AGV 控制」页面直连小车时使用的登录账号（与 SSH 登录的 AGV 账号不同）', hint: '默认 admin' },
  'agv_control.password': { label: 'AGV 控制密码', desc: '「AGV 控制」页面直连小车时使用的登录密码，本机明文可见，远程隐藏；默认 Hik@456++', hint: '与 SSH 登录密码不同' },
  'agv_control.protocol': { label: '协议选择', desc: '连接前探测 9000 端口挑战包并自动选择；也可强制指定', hint: 'auto / new / old' },
  'agv_control.probe_port': { label: '探测端口', desc: 'TCP 探测与旧协议登录端口', hint: '默认 9000' },
  'agv_control.tls_port': { label: '新协议 TLS 端口', desc: '新协议登录与控制使用的 TLS 端口', hint: '默认 9002' },
  'agv_control.legacy_port': { label: '旧协议控制端口', desc: '旧协议客户端连接 AGV 的控制端口', hint: '默认 8060' },
  'agv_control.bind_port': { label: '旧协议回调端口', desc: '旧协议本机监听、等待 AGV 回连的端口（被占用时自动改用临时端口）；防火墙需放行', hint: '默认 8060' },
  'agv_control.connect_timeout': { label: '连接超时(秒)', desc: '探测/TCP/TLS 建连与指令等待应答的超时时间' },
  'agv_control.accept_timeout': { label: '等待回连超时(秒)', desc: '旧协议等待 AGV 回连本机端口的超时时间' },
  'agv_control.heartbeat_timeout': { label: '心跳超时(秒)', desc: '超过该时间未收到设备任何数据即判定断线并触发自动重连' },
  'agv_control.status_interval': { label: '状态轮询间隔(秒)', desc: '新协议每间隔发送 msgType 7 请求状态，同时作为连接保活' },
  'agv_control.motion_lease_ms': { label: '运动租约(ms)', desc: '前端按住期间需在租约内续发运动指令；松开或网络中断后后端自动发送停止帧' },
  'agv_control.max_linear_speed': { label: '最大线速度(mm/s)', desc: '平移速度上限，超过将被拒绝' },
  'agv_control.max_rot_speed': { label: '最大旋转速度', desc: '旋转速度上限，超过将被拒绝' },
  'agv_control.max_move_duration': { label: '单次运动最大时长(秒)', desc: '显式 duration 运动单次允许的最长持续时间' },
  'agv_control.reconnect_enabled': { label: '启用自动重连', desc: '断线后按指数退避自动重连（关闭后所有会话都不会自动重连）' },
  'agv_control.reconnect_base_delay': { label: '重连基础间隔(秒)', desc: '首次自动重连等待时间，之后逐次翻倍' },
  'agv_control.reconnect_max_delay': { label: '重连最大间隔(秒)', desc: '自动重连等待时间上限' },
  'agv_control.reconnect_max_attempts': { label: '自动重连最大次数', desc: '断线后最多自动重连的次数，达到上限后停止重试，可手动重新连接' },
  'agv_control.auto_reconnect_default': { label: '新会话默认自动重连', desc: '新建连接时「自动重连」开关的默认状态' },
  'agv_control.lan_type': { label: '新协议 lan_type', desc: '中文系统填 0，其他语言系统填 1', hint: '0 / 1' },
  'agv_control.client_info': { label: '作业员编号', desc: '新协议 CtrlLoginInfo.client_info，可留空' },
  'agv_control.local_ip': { label: '本机 IP 覆盖', desc: '登录/旧协议长连接上报的本机 IP，留空自动探测' },
  'agv_control.cert_dir': { label: 'TLS 客户端证书目录', desc: '存放 kclient.key.pem / kclient.cert.pem / tclient.cert.pem 的目录', hint: '默认 certs/agv' },
  'agv_control.tls_verify': { label: '校验服务端证书', desc: '开启后使用 tclient.cert.pem 校验证书（与 App 一致默认不校验）' },
  'agv_control.max_sessions': { label: '最大会话数', desc: 'AGV 控制页面同时保留的会话上限' },
  'agv_control.max_log_entries': { label: '日志条数上限', desc: '每个会话保留的事件日志条数' },
  'agv_control.max_preview_bytes': { label: '单条日志最大字符', desc: '单条事件日志文本最多展示的字符数' },

  'admin.allowed_hosts': { label: '远程管理白名单 IP', desc: '允许远程重启服务、读写 config.toml 的来源 IP 列表；为空时仅本机可操作，本机始终允许。加入白名单的来源在设置页与本机一样可编辑，并能看到明文密钥，请只填可信管理端。反向代理场景需把代理 IP 加入白名单', hint: '如 192.168.1.100' },
  'project.name': { label: '项目名称', desc: '当前项目名，随 config.toml 保存；一个项目一份配置文件，切换项目请到「项目配置」页', hint: '如 xx项目' },

  'webshell.enabled': { label: '启用 Web Shell', desc: '关闭后隐藏前端菜单并拒绝所有连接' },
  'webshell.allowed_hosts': { label: '允许访问的 IP', desc: 'Web Shell 访问白名单' },
  'webshell.max_sessions': { label: '最大并发会话', desc: '同一时间允许的最大 Web Shell 会话数' },
  'webshell.buffer_size_kb': { label: '缓冲区大小(KB)', desc: '终端输出历史缓冲区，刷新页面时回放' },
  'webshell.disconnect_timeout': { label: '断连超时(秒)', desc: '断开后保留进程的时间，期间刷新页面可恢复' },
  'webshell.cols': { label: '终端列宽', desc: '默认 PTY 列数' },
  'webshell.rows': { label: '终端行高', desc: '默认 PTY 行数' },

  'tcp_client.max_sessions': { label: '最大会话数', desc: '同时保留的 TCP 调试会话数上限，超出后需先删除不用的会话' },
  'tcp_client.max_log_entries': { label: '收发记录上限', desc: '每个会话保留的收发记录条数，超出后丢弃最旧的记录' },
  'tcp_client.max_preview_bytes': { label: '单条预览字节数', desc: '每条记录最多展示/解码的字节数，超出部分不显示' },
  'tcp_client.connect_timeout': { label: '连接超时(秒)', desc: '建立 TCP 连接的最长等待时间' },
  'tcp_client.reconnect_delay': { label: '重连间隔(秒)', desc: '开启自动重连后，两次重连之间的等待时间' },
  'tcp_client.allow_hosts': { label: '允许连接的主机', desc: '白名单，留空表示不限制；非空时只能连接列表内主机' },

  'user_script.enabled': { label: '启用用户脚本', desc: '关闭后用户脚本接口一律返回 403' },
  'user_script.allow_remote': { label: '允许远程调用', desc: '默认仅允许本机调用；开启后非本机调用必须携带正确的 API Key' },
  'user_script.api_key': { label: 'API Key', desc: '远程调用时校验的请求头 X-API-Key，留空表示拒绝一切远程调用；本机明文可见' },
  'user_script.timeout_ms': { label: '执行超时(ms)', desc: '单次脚本执行的墙钟超时，超时直接终止子进程', hint: '50 - 60000' },
  'user_script.max_memory_mb': { label: '内存上限(MB)', desc: 'Lua 解释器可分配的内存硬上限', hint: '8 - 1024' },
  'user_script.max_payload_kb': { label: '请求体上限(KB)', desc: '提交脚本时请求体（含源码）的体积上限', hint: '1 - 8192' },
  'user_script.max_script_kb': { label: '脚本大小上限(KB)', desc: '单个脚本源码的体积上限', hint: '1 - 2048' },
  'user_script.max_result_kb': { label: '结果大小上限(KB)', desc: '返回结果 JSON 的体积上限', hint: '1 - 8192' },
  'user_script.max_log_lines': { label: '日志行数上限', desc: '单次执行保留的 print / console 日志行数', hint: '1 - 2000' },
  'user_script.max_concurrency': { label: '最大并发执行数', desc: '同时运行的脚本数上限，超出直接拒绝请求', hint: '1 - 32' },
  'user_script.max_depth': { label: '结果嵌套深度上限', desc: '结果 JSON 的最大嵌套层级，防止爆栈', hint: '4 - 256' },
  'user_script.max_nodes': { label: '结果节点数上限', desc: '结果 JSON 的最大节点数，防止超大表', hint: '100 - 2000000' },

  'user_script.http.enabled': { label: '启用脚本 HTTP', desc: '关闭后脚本里的 http.get / http.post 一律失败' },
  'user_script.http.allowed_hosts': { label: 'HTTP 主机白名单', desc: '留空表示不限制；支持 *.example.com 通配（不含裸域）' },
  'user_script.http.blocked_hosts': { label: 'HTTP 主机黑名单', desc: '优先级高于白名单，命中的主机一律拒绝' },
  'user_script.http.allow_private_hosts': { label: '允许访问内网地址', desc: '默认禁止内网/回环/链路本地地址（防 SSRF），访问内网接口需开启' },
  'user_script.http.timeout_ms': { label: 'HTTP 超时(ms)', desc: '单次外部 HTTP 请求超时，整体仍受执行超时约束', hint: '100 - 60000' },
  'user_script.http.max_request_kb': { label: 'HTTP 请求体上限(KB)', desc: '单次脚本 HTTP 请求体大小上限', hint: '1 - 8192' },
  'user_script.http.max_response_kb': { label: 'HTTP 响应体上限(KB)', desc: '单次脚本 HTTP 响应体大小上限', hint: '1 - 8192' },
  'user_script.http.max_requests_per_run': { label: '单次执行请求数', desc: '一次脚本执行中最多发起的 HTTP 请求数', hint: '1 - 64' },
  'user_script.http.max_redirects': { label: '最大重定向次数', desc: '跟随 HTTP 重定向的最大跳数', hint: '0 - 10' },
  'user_script.http.user_agent': { label: 'User-Agent', desc: '脚本 HTTP 请求使用的 User-Agent 头' },

  'chat.expire_days': { label: '消息保留天数', desc: '聊天记录在 Redis 中的 TTL 天数' },

  'ai.enabled': { label: '启用 AI 助手', desc: '关闭后 /api/ai/* 一律返回 403，菜单里的问题也不再被回答' },
  'ai.base_url': { label: '接口地址', desc: '任何 OpenAI 兼容端点均可：火山方舟 https://ark.cn-beijing.volces.com/api/v3、DeepSeek https://api.deepseek.com/v1、本地 Ollama http://127.0.0.1:11434/v1', hint: 'https://host/v1' },
  'ai.model': { label: '模型名', desc: '填端点支持的模型 ID 或推理接入点 ID（如 ep-xxx）' },
  'ai.api_key': { label: 'API Key', desc: '调用模型服务的密钥，保存在 config.toml；本机设置页明文可见，远程不下发' },
  'ai.allow_write': { label: '允许 AI 下发指令', desc: '默认只读：AI 只能查询车辆、任务、日志、地图。开启后才可以派单、取消任务、改配置（危险接口仍需逐次确认）' },
  'ai.require_confirm': { label: '危险操作需确认', desc: '动车、取消任务、清日志、改配置这类接口，AI 发起后会在对话页弹出确认，你点"确认执行"才真的下发' },
  'ai.allow_remote': { label: '允许远程调用 AI 接口', desc: '默认仅本机客户端可用。从别的电脑打开本页要用 AI，需要开启并设置远程 API Key' },
  'ai.api_key_remote': { label: '远程调用 Key', desc: 'allow_remote 开启后，非本机调用 /api/ai/* 需带请求头 X-API-Key' },
  'ai.max_tool_rounds': { label: '最多查询轮次', desc: '一个问题允许 AI 往返几轮（每轮都会重发整段上下文，越大越费 token）', hint: '1 - 20，默认 8' },
  'ai.result_budget_bytes': { label: '单次返回预算(字节)', desc: '一个接口返回给模型的最大体积，超出会继续裁行、裁字段。调小更省 token，调大看得更全', hint: '2000 - 30000，默认 6000' },
  'ai.list_row_limit': { label: '列表默认行数上限', desc: '接口返回数组时最多给模型几行，模型也可以自己用 row_limit 收紧', hint: '默认 30' },
  'ai.str_limit': { label: '单字段文本上限(字)', desc: '日志、报错这类长文本字段保留的前缀字数', hint: '默认 220' },
  'ai.max_context_chars': { label: '上下文字符上限', desc: '超过后把更早的工具结果压成一行摘要，防止长对话把 token 烧光', hint: '默认 60000' },
  'ai.max_api_calls': { label: '单次提问调用上限', desc: '一个问题最多调用几个接口，超出后不再执行并提示模型收敛回答。调太小会答不全，调大会出现无关调用', hint: '默认 6' },
  'ai.max_search_calls': { label: '接口检索次数上限', desc: '模型换关键词检索接口清单的次数上限，防止反复试探', hint: '默认 2' },
  'ai.legacy_apis': { label: '暴露 RCS 3.x 遗留接口', desc: '默认关闭：现场是 RCS 4.x 时，XML 地图、build_from_raw、ZeroMQ 等旧接口不进检索结果，模型就不会去调', hint: '仅旧 3.x 系统开启' },
  'ai.upstream_probe': { label: '调用前预检上游', desc: '调 RCS/WCS 接口前先探一次 TCP 是否可达。离线或跨网现场保持开启：连不上会立刻告知并停止调用该系统，而不是每个接口都卡到超时把次数耗光' },
  'ai.probe_timeout_s': { label: '预检超时(秒)', desc: '探测上游 TCP 的等待时间，超时就判为不可达', hint: '0.5 - 5，默认 2' },
  'ai.allow_extra_apis': { label: '额外放开的接口', desc: '默认不对 AI 开放的接口（前端管线、二进制下载、3.x 遗留）既检索不到也调不动。确有需要时在这里按 glob 显式加回', hint: 'glob，如 /api/shell/status' },
  'ai.temperature': { label: '温度', desc: '运维问答建议 0.1-0.3，越高越发散但也更容易编造', hint: '0 - 1' },
  'ai.timeout_s': { label: '请求超时(秒)', desc: '单次模型请求的超时时间' },
  'ai.deny_apis': { label: '禁用接口', desc: 'AI 绝对不能调用的接口路径（精确匹配），如 ["/api/rcms/build_from_raw"]' },
  'ai.readonly_post': { label: '视为查询的 POST', desc: '默认已包含 find_/get_/query 这类动作；留空用内置规则。在这里加路径可让写接口的 POST 也按只读放行', hint: 'glob，如 */batch_query' },
  'ai.dangerous': { label: '视为危险的接口', desc: '留空用内置规则（动车、取消任务、清日志、开 shell…）。命中的接口即使 allow_write=true 也要逐次确认', hint: 'glob，如 */cancel_task_chain' },
  'ai.system_hint': { label: '现场约定', desc: '追加到系统提示的一句话，写你厂里的固定前提，如"只关注 BB 厂区，车号 1-20"' },

  'update.update_url': { label: '更新服务器地址', desc: 'AGVmon 更新服务器 URL', hint: 'http(s)://host:port' },
  'update.channel': { label: '更新通道', desc: 'stable 正式版 / beta 测试版', hint: 'stable / beta' },
  'update.auto_check': { label: '自动检查更新', desc: '启动时自动检查是否有新版本' },
  'update.check_interval_hours': { label: '检查间隔(小时)', desc: '自动检查更新的时间间隔' },
}

// 旧 RCS 3.x / 重复配置不在设置页展示（仍保留在 config.toml，避免误改）
const HIDDEN_CONFIG_KEYS = new Set([
  'test',               // 旧 WCS 联调开关
  'rcms.hash',          // 4.x Portal 登录固定使用 SHA-256 / SHA-512
  'rcms.rcms_rest_api', // 与 rcms.host 重复，4.x 统一走 Portal 地址
  'project.initialized',   // 初始化引导标记，不手动编辑
])

// ── 分类 ──────────────────────────────────────────────────
// 一级分类：不再按 config.toml 每个 section 展开，归并为 3 个大类
const SECTION_CATEGORY = {
  rcms: 'RCS 4.x 连接',
  realtime: 'RCS 4.x 连接',
  EXMQ: 'RCS 4.x 连接',
  web: '服务与运行',
  redis: '服务与运行',
  admin: '服务与运行',
  project: '服务与运行',
  update: '服务与运行',
  agvlog: '服务与运行',
  '': '服务与运行',
  agv: '工具与扩展',
  agv_control: '工具与扩展',
  webshell: '工具与扩展',
  tcp_client: '工具与扩展',
  user_script: '工具与扩展',
  chat: '工具与扩展',
  ai: '工具与扩展',
}
// 个别字段虽然位于 [rcms]，但属于独立扩展系统
const KEY_CATEGORY = {
  'rcms.wcs_rest_api': '工具与扩展',
  'rcms.wcs_log_base': '工具与扩展',
  'rcms.alarm_poll_interval': '服务与运行',
  'rcms.alarm_tip': '服务与运行',
  'rcms.alarm_clear_time': '服务与运行',
  'rcms.alarm_history_max_rows': '服务与运行',
  'zmq_auto': 'RCS 4.x 连接',
  'zmq_auto_kill_timedelta': 'RCS 4.x 连接',
}
const CATEGORY_ORDER = ['RCS 4.x 连接', '服务与运行', '工具与扩展', '其他']
// 一级分类色用于圆点与二级分类标题，二级标题与一级标题形成明显区分
const CATEGORY_COLORS = {
  'RCS 4.x 连接': '#2080f0',
  '服务与运行': '#18a058',
  '工具与扩展': '#8b5cf6',
  '其他': '#f0a020',
}

const secretKeys = ref(new Set())

function secretPlaceholder(key) {
  return secretKeys.value.has(key) ? '已保存（留空表示不修改）' : '未设置'
}

function categoryColor(name) {
  return CATEGORY_COLORS[name] || '#18a058'
}

// 密钥类字段：后端对不在白名单的远程访问会过滤掉，本机/白名单访问仍然拿得到明文，
// 所以这里默认打码显示，避免设置页一投屏/一截图就把 key 漏出去。
const SECRET_KEY_RE = /(password|passwd|pwd|secret|token|api_?key|access_key|private_key|credential|authorization)/i
function isSecretKey(key) {
  return SECRET_KEY_RE.test(String(key || ''))
}

const CATEGORY_ICONS = {
  'RCS 4.x 连接': LinkOutlined,
  '服务与运行': CloudServerOutlined,
  '工具与扩展': ToolOutlined,
  '其他': ToolOutlined,
}
function categoryIcon(name) {
  return CATEGORY_ICONS[name] || ToolOutlined
}

// 二级分类：显式字段优先，其余按 section 归组
const SECTION_SUBCATEGORY = {
  '': '服务运行',
  rcms: 'RCS Portal',
  realtime: '实时数据',
  EXMQ: 'EXMQ (MQTT)',
  web: 'Web 服务',
  redis: 'Redis',
  agv: 'AGV 连接',
  agv_control: 'AGV 控制',
  webshell: 'Web Shell',
  tcp_client: 'TCP 调试',
  user_script: 'Lua 用户脚本',
  update: '更新检查',
  agvlog: '日志与解析',
  admin: '管理白名单',
  project: '项目信息',
  chat: '聊天记录',
  ai: 'AI 助手',
}
const KEY_SUBCATEGORY = {
  'rcms.wcs_rest_api': 'WCS 扩展',
  'rcms.wcs_log_base': 'WCS 扩展',
  'rcms.monitor_udp_enabled': '监控数据UDP',
  'rcms.monitor_udp_host': '监控数据UDP',
  'rcms.monitor_udp_port': '监控数据UDP',
  'rcms.alarm_poll_interval': '告警服务',
  'rcms.alarm_tip': '告警服务',
  'rcms.alarm_clear_time': '告警服务',
  'rcms.alarm_history_max_rows': '告警服务',
  'zmq_auto': '实时数据',
  'zmq_auto_kill_timedelta': '实时数据',
}
const SUBCATEGORY_META = {
  'RCS Portal': { order: 0, desc: 'Portal 登录地址、账号与默认地图' },
  '实时数据': { order: 1, desc: '机器人实时状态源与自动启停策略' },
  'EXMQ (MQTT)': { order: 2, desc: 'RCS 4.x 机器人状态消息队列；地址取自 ops 网络拓扑 tcp-default 的外部访问地址' },
  '监控数据UDP': { order: 3, desc: 'RCS 监控服务的 RCS$ 报文：封锁区、机器人状态/路径与有效车数' },

  'Web 服务': { order: 10, desc: 'HTTP 监听地址、端口与进程数' },
  'Redis': { order: 11, desc: '聊天记录等缓存的存储位置' },
  '服务运行': { order: 12, desc: '日志级别等基础运行参数' },
  '日志与解析': { order: 13, desc: 'AGV 日志解析方式' },
  '告警服务': { order: 15, desc: '告警轮询间隔、提示开关、本地清理时长与平台告警历史拉取上限' },
  '更新检查': { order: 14, desc: '版本更新服务器与检查策略' },
  '管理白名单': { order: 16, desc: '允许远程重启与修改配置的来源白名单' },
  '项目信息': { order: 9, desc: '当前项目名称与配置归属' },

  'AGV 连接': { order: 20, desc: 'SSH 登录 AGV 时依次尝试的账号密码' },
  'AGV 控制': { order: 20.5, desc: 'RoboLink 直连控制：登录账号（默认 admin / Hik@456++）、端口、心跳、重连与安全限速' },
  'Web Shell': { order: 21, desc: '客户端终端访问与会话限制' },
  'TCP 调试': { order: 22, desc: '通用 TCP 客户端会话与记录限制' },
  'Lua 用户脚本': { order: 23, desc: '脚本沙箱、资源与并发限制' },
  '脚本 HTTP': { order: 24, desc: '脚本访问外部 HTTP 的权限与限额' },
  'WCS 扩展': { order: 25, desc: '旧 WCS 仓储系统接口，仅扩展工具使用' },
  '聊天记录': { order: 26, desc: '聊天消息保留时长' },
  'AI 助手': { order: 27, desc: '模型接入、可调用接口范围与 token 预算' },
  '其他': { order: 99, desc: '' },
}

function subcategoryOf(key) {
  if (key.startsWith('user_script.http.')) return '脚本 HTTP'
  if (KEY_SUBCATEGORY[key]) return KEY_SUBCATEGORY[key]
  const section = key.includes('.') ? key.split('.')[0] : ''
  return SECTION_SUBCATEGORY[section] || '其他'
}

// 常用字段优先展示，其余按 key 排序
const FIELD_ORDER = {
  'rcms.host': 0,
  'rcms.username': 1,
  'rcms.password': 2,
  'rcms.map_code': 3,
  'rcms.monitor_udp_enabled': 4,
  'rcms.monitor_udp_host': 5,
  'rcms.monitor_udp_port': 6,
  'rcms.alarm_poll_interval': 7,
  'rcms.alarm_tip': 8,
  'rcms.alarm_clear_time': 9,
  'rcms.alarm_history_max_rows': 10,

  'realtime.source': 10,
  'zmq_auto': 11,
  'zmq_auto_kill_timedelta': 12,

  'EXMQ.host': 20,
  'EXMQ.port': 21,
  'EXMQ.username': 22,
  'EXMQ.password': 23,
  'EXMQ.topic': 24,

  'web.host': 30,
  'web.port': 31,
  'web.workers': 32,

  'redis.host': 40,
  'redis.port': 41,
  'redis.db': 42,

  'log_level': 50,
  'log_cache_idle_seconds': 55,
  'agvlog.parser': 60,

  'update.update_url': 70,
  'update.channel': 71,
  'update.auto_check': 72,
  'update.check_interval_hours': 73,

  'admin.allowed_hosts': 80,
  'project.name': 81,

  'agv.usernames': 90,
  'agv.passwords': 91,

  'agv_control.username': 92.1,
  'agv_control.password': 92.2,
  'agv_control.protocol': 92.3,
  'agv_control.probe_port': 92.4,
  'agv_control.tls_port': 92.5,
  'agv_control.legacy_port': 92.6,
  'agv_control.bind_port': 92.7,
  'agv_control.connect_timeout': 92.8,
  'agv_control.accept_timeout': 92.9,
  'agv_control.heartbeat_timeout': 93.0,
  'agv_control.status_interval': 93.1,
  'agv_control.motion_lease_ms': 93.2,
  'agv_control.max_linear_speed': 93.3,
  'agv_control.max_rot_speed': 93.4,
  'agv_control.max_move_duration': 93.5,
  'agv_control.reconnect_enabled': 93.6,
  'agv_control.reconnect_base_delay': 93.7,
  'agv_control.reconnect_max_delay': 93.8,
  'agv_control.reconnect_max_attempts': 93.85,
  'agv_control.auto_reconnect_default': 93.9,
  'agv_control.lan_type': 94.0,
  'agv_control.client_info': 94.1,
  'agv_control.local_ip': 94.2,
  'agv_control.cert_dir': 94.3,
  'agv_control.tls_verify': 94.4,
  'agv_control.max_sessions': 94.5,
  'agv_control.max_log_entries': 94.6,
  'agv_control.max_preview_bytes': 94.7,

  'webshell.enabled': 100,
  'webshell.allowed_hosts': 101,
  'webshell.max_sessions': 102,
  'webshell.buffer_size_kb': 103,
  'webshell.disconnect_timeout': 104,
  'webshell.cols': 105,
  'webshell.rows': 106,

  'tcp_client.max_sessions': 110,
  'tcp_client.max_log_entries': 111,
  'tcp_client.max_preview_bytes': 112,
  'tcp_client.connect_timeout': 113,
  'tcp_client.reconnect_delay': 114,
  'tcp_client.allow_hosts': 115,

  'user_script.enabled': 120,
  'user_script.allow_remote': 121,
  'user_script.api_key': 122,
  'user_script.timeout_ms': 123,
  'user_script.max_memory_mb': 124,
  'user_script.max_payload_kb': 125,
  'user_script.max_script_kb': 126,
  'user_script.max_result_kb': 127,
  'user_script.max_log_lines': 128,
  'user_script.max_concurrency': 129,
  'user_script.max_depth': 130,
  'user_script.max_nodes': 131,

  'user_script.http.enabled': 140,
  'user_script.http.allowed_hosts': 141,
  'user_script.http.blocked_hosts': 142,
  'user_script.http.allow_private_hosts': 143,
  'user_script.http.timeout_ms': 144,
  'user_script.http.max_request_kb': 145,
  'user_script.http.max_response_kb': 146,
  'user_script.http.max_requests_per_run': 147,
  'user_script.http.max_redirects': 148,
  'user_script.http.user_agent': 149,

  'rcms.wcs_rest_api': 150,
  'rcms.wcs_log_base': 151,

  'chat.expire_days': 160,

  'ai.enabled': 170,
  'ai.base_url': 171,
  'ai.model': 172,
  'ai.api_key': 173,
  'ai.allow_write': 174,
  'ai.require_confirm': 175,
  'ai.allow_remote': 176,
  'ai.api_key_remote': 177,
  'ai.max_tool_rounds': 178,
  'ai.result_budget_bytes': 179,
  'ai.list_row_limit': 180,
  'ai.max_context_chars': 181,
  'ai.str_limit': 182,
  'ai.max_api_calls': 183,
  'ai.max_search_calls': 184,
  'ai.legacy_apis': 185,
  'ai.upstream_probe': 185.1,
  'ai.probe_timeout_s': 185.2,
  'ai.allow_extra_apis': 189.5,
  'ai.temperature': 186,
  'ai.timeout_s': 184,
  'ai.deny_apis': 187,
  'ai.readonly_post': 188,
  'ai.dangerous': 189,
  'ai.system_hint': 190,
}

function metaOf(key) {
  return FIELD_META[key] || { label: key, desc: '', hint: '' }
}

// ── 扁平化 ──
function flattenConfig(obj, prefix = '') {
  const result = {}
  for (const [k, v] of Object.entries(obj)) {
    const full = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      Object.assign(result, flattenConfig(v, full))
    } else {
      result[full] = v
    }
  }
  return result
}

// ── 类型 ──
function inferType(v) {
  if (typeof v === 'boolean') return 'bool'
  if (typeof v === 'number') return Number.isInteger(v) ? 'int' : 'float'
  if (typeof v === 'string') return 'str'
  if (Array.isArray(v)) return 'list'
  return 'object'
}

function inferItemType(arr) {
  if (!arr || !arr.length) return 'str'
  const t = typeof arr[0]
  if (t === 'boolean') return 'bool'
  if (t === 'number') return 'number'
  if (t === 'string') return 'str'
  return 'object'
}

// ── 分组（一级分类 → 二级分类 → 字段） ──
const configGroups = computed(() => {
  const map = {}
  for (const key of Object.keys(editData).sort()) {
    if (HIDDEN_CONFIG_KEYS.has(key)) continue
    const sec = key.includes('.') ? key.split('.')[0] : ''
    const category = KEY_CATEGORY[key] || SECTION_CATEGORY[sec] || '其他'
    const subName = subcategoryOf(key)
    if (!map[category]) map[category] = {}
    if (!map[category][subName]) map[category][subName] = []

    const val = editData[key]
    const type = inferType(val)
    const field = { key, type, meta: metaOf(key) }
    if (type === 'list') field.itemType = inferItemType(val)
    map[category][subName].push(field)
  }

  return CATEGORY_ORDER.filter(name => map[name]).map((name) => {
    const subgroups = Object.entries(map[name])
      .map(([subName, fields]) => ({
        name: subName,
        desc: SUBCATEGORY_META[subName]?.desc || '',
        fields: fields.sort(
          (a, b) => (FIELD_ORDER[a.key] ?? 999) - (FIELD_ORDER[b.key] ?? 999)
            || a.key.localeCompare(b.key),
        ),
      }))
      .sort(
        (a, b) => (SUBCATEGORY_META[a.name]?.order ?? 99)
          - (SUBCATEGORY_META[b.name]?.order ?? 99),
      )

    return {
      name,
      subgroups,
      count: subgroups.reduce((total, sub) => total + sub.fields.length, 0),
    }
  })
})

// 二级分类默认折叠；用户展开后保留状态
watch(configGroups, (groups) => {
  for (const group of groups) {
    if (!Array.isArray(expandedSubNames[group.name])) {
      expandedSubNames[group.name] = []
    }
  }
}, { immediate: true })

// ── 配置搜索 ──
const isSearching = computed(() => searchQuery.value.trim().length > 0)
const filteredGroups = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  if (!q) return configGroups.value

  const hit = (value) => String(value ?? '').toLowerCase().includes(q)
  return configGroups.value
    .map((group) => {
      const subgroups = group.subgroups
        .map((sub) => {
          const subHit = hit(sub.name) || hit(sub.desc)
          const fields = subHit
            ? sub.fields
            : sub.fields.filter((field) =>
              hit(field.key) || hit(field.meta.label) || hit(field.meta.desc) || hit(field.meta.hint))
          return { ...sub, fields }
        })
        .filter((sub) => sub.fields.length)
      return {
        ...group,
        subgroups,
        count: subgroups.reduce((total, sub) => total + sub.fields.length, 0),
      }
    })
    .filter((group) => group.subgroups.length)
})
const filteredCount = computed(() => filteredGroups.value.reduce((total, group) => total + group.count, 0))
const totalCount = computed(() => configGroups.value.reduce((total, group) => total + group.count, 0))

// 搜索时自动展开命中的二级分类，同时允许手动收起；搜索结果变化时重置
const searchCollapsed = reactive({})
function expandedSubNamesFor(group) {
  if (!isSearching.value) return expandedSubNames[group.name] || []
  const collapsed = searchCollapsed[group.name] || []
  return group.subgroups.map((sub) => sub.name).filter((name) => !collapsed.includes(name))
}
function onSubExpand(group, names) {
  if (!isSearching.value) {
    expandedSubNames[group.name] = names
    return
  }
  searchCollapsed[group.name] = group.subgroups
    .map((sub) => sub.name)
    .filter((name) => !names.includes(name))
}
watch(searchQuery, () => {
  for (const key of Object.keys(searchCollapsed)) delete searchCollapsed[key]
})

// ── 列表操作 ──
function addListItem(key, itemType) {
  if (!Array.isArray(editData[key])) editData[key] = []
  const defaults = { str: '', number: 0, bool: false, object: '' }
  editData[key].push(defaults[itemType] ?? '')
}

function removeListItem(key, idx) {
  if (Array.isArray(editData[key]) && editData[key].length > 1) {
    editData[key].splice(idx, 1)
  }
}

// ── 加载 ──
async function loadConfig() {
  loading.value = true
  canEdit.value = false
  try {
    const res = await fetch('/api/rcms/get_config')
    const data = await res.json()
    if (data.message === 'success') {
      const flat = flattenConfig(data.data)
      for (const k of Object.keys(editData)) delete editData[k]
      Object.assign(editData, flat)
      originalData.value = JSON.parse(JSON.stringify(flat))
      // 敏感字段对 本机/白名单 直接返回明文；secrets_set 只在未配置时用于占位提示
      secretKeys.value = new Set(data.secrets_set || [])
      // 后端按是否本机 / 是否在 [admin] allowed_hosts 白名单内决定能否编辑
      canEdit.value = data.can_write === true
    } else {
      message.error('加载配置失败')
    }
  } catch (e) {
    message.error('加载失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

function reloadConfig() { loadConfig().then(() => message.success('已重新加载')) }

function onReloadClick() {
  if (!changedCount.value) { reloadConfig(); return }
  dialog.warning({
    title: '放弃未保存的修改？',
    content: `重新加载会丢弃当前 ${changedCount.value} 项未保存的改动。`,
    positiveText: '放弃并重新加载',
    negativeText: '取消',
    onPositiveClick: () => reloadConfig(),
  })
}

// ── 保存 ──
function previewChanges() {
  const changes = getChanges()
  if (!changes.length) return
  changesData.value = changes
  showChangesModal.value = true
}

function saveAllConfig() {
  const changes = getChanges()
  if (!changes.length) { message.warning('没有修改'); return }
  changesData.value = changes
  showChangesModal.value = true
}

function discardChanges() {
  loadConfig().then(() => message.success('已放弃未保存的修改'))
}

async function confirmSave() {
  showChangesModal.value = false
  saving.value = true
  try {
    const payload = {}
    for (const c of getChanges()) payload[c.key] = c.new
    const res = await fetch('/api/rcms/update_config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const r = await res.json()
    if (r.message === 'success') {
      message.success('已保存')
      originalData.value = JSON.parse(JSON.stringify(editData))
    } else {
      message.error('保存失败: ' + (r.errors?.[0] || ''))
    }
  } catch (e) {
    message.error('保存失败: ' + e.message)
  } finally {
    saving.value = false
  }
}

function cancelSave() { showChangesModal.value = false }

// ── 变更 ──
function getChanges() {
  const changes = []
  const orig = originalData.value
  for (const k of Object.keys(editData)) {
    if (JSON.stringify(orig[k]) !== JSON.stringify(editData[k])) {
      changes.push({ key: k, old: orig[k], new: editData[k] })
    }
  }
  return changes
}

const changedKeys = computed(() => new Set(getChanges().map(change => change.key)))
const changedCount = computed(() => changedKeys.value.size)

function isFieldModified(key) {
  return changedKeys.value.has(key)
}

function formatValue(v) {
  if (typeof v === 'boolean') return v ? 'true' : 'false'
  if (v === null || v === undefined) return '-'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

onMounted(async () => {
  loadClientVersions()
  loadConfig()
  loadBackendVersion().catch(() => {})

  // 背景设置与 App/主题共用同一次请求
  await loadFromServer()
  const s = bgSettings.value || {}
  bgBodyOpacity.value = s.body_opacity ?? 1
  bgFilter.value = s.filter ?? 'none'
  bgFilterStrength.value = s.strength ?? s.blur ?? 0
  bgSettingsSaved.value = {
    body_opacity: bgBodyOpacity.value,
    filter: bgFilter.value,
    strength: bgFilterStrength.value,
  }

  // settings 接口总会返回默认值，因此用图片加载结果判断是否存在可用背景
  const probe = new Image()
  probe.onload = () => { bgExists.value = true }
  probe.onerror = () => { bgExists.value = false }
  probe.src = '/api/util/background?' + bgCacheKey.value

  // Only apply background to body if locally enabled
  if (hasCustomBg.value) {
    applyBodyBg({ body_opacity: bgBodyOpacity.value, filter: bgFilter.value, strength: bgFilterStrength.value })
  }

  accentSaved.value = accentColor.value
})
</script>

<style scoped>
.setting-page {
  --accent: #18a058;
  --control-w: 320px;
  /* Naive 的主题变量只注入到组件内部，自定义面板需要自带一套 */
  --n-color: #fff;
  --n-color-embedded: #f5f6f8;
  --n-border-color: #ebebf0;
  --n-text-color-1: rgb(31, 34, 37);
  --n-text-color-2: rgb(51, 54, 57);
  --n-text-color-3: rgb(118, 124, 130);
  max-width: 900px;
  margin: 22px auto 48px;
  padding: 0 16px;
}

[data-theme='dark'] .setting-page {
  --n-color: #18181c;
  --n-color-embedded: rgba(255, 255, 255, 0.07);
  --n-border-color: rgba(255, 255, 255, 0.12);
  --n-text-color-1: rgba(255, 255, 255, 0.9);
  --n-text-color-2: rgba(255, 255, 255, 0.82);
  --n-text-color-3: rgba(255, 255, 255, 0.52);
}

/* ── 页头 ── */
.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  padding: 4px 4px 18px;
}

.page-title {
  margin: 0;
  font-size: 24px;
  line-height: 1.25;
  font-weight: 700;
  letter-spacing: -0.02em;
}

.page-subtitle {
  margin: 5px 0 0;
  font-size: 13px;
  color: var(--n-text-color-3);
}

.env-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  flex-shrink: 0;
  padding: 5px 11px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 12px;
  white-space: nowrap;
}

.env-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 0 3px color-mix(in srgb, currentColor 16%, transparent);
}

.env-pill.is-local {
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 9%, transparent);
  border-color: color-mix(in srgb, var(--accent) 22%, transparent);
}

.env-pill.is-remote {
  color: #f0a020;
  background: rgba(240, 160, 32, 0.09);
  border-color: rgba(240, 160, 32, 0.22);
}

/* ── 面板 ── */
.panel {
  background: var(--n-color);
  border: 1px solid var(--n-border-color);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.04), 0 16px 36px -28px rgba(16, 24, 40, 0.45);
  overflow: hidden;
  animation: panel-in 0.35s cubic-bezier(0.22, 0.61, 0.36, 1) both;
}

.panel + .panel {
  margin-top: 16px;
}

@keyframes panel-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }

  to {
    opacity: 1;
    transform: none;
  }
}

.panel-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 15px 20px;
  border-bottom: 1px solid var(--n-border-color);
  background: color-mix(in srgb, var(--n-color) 94%, var(--accent) 2%);
}

.panel-icon {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  border-radius: 9px;
  flex-shrink: 0;
  font-size: 17px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 12%, transparent);
}

.panel-heading {
  min-width: 0;
  flex: 1;
}

.panel-heading h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  line-height: 1.3;
}

.panel-heading p {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--n-text-color-3);
}

.panel-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}

.version-chip {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
  white-space: nowrap;
}

/* ── 客户端行 ── */
.row-list {
  padding: 6px 10px;
}

/* ── 客户端分组折叠 ── */
.client-collapse {
  margin: 2px 0 4px;
}

.client-collapse :deep(.n-collapse-item) {
  border-top: 1px solid var(--n-border-color, rgba(125, 125, 125, 0.16));
}

.client-collapse :deep(.n-collapse-item:first-child) {
  border-top: none;
}

.client-collapse :deep(.n-collapse-item__header) {
  padding: 12px 16px;
}

.client-collapse :deep(.n-collapse-item__content-inner) {
  padding: 0 6px 8px;
}

.client-group-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}

.client-group-title {
  font-size: 14px;
  font-weight: 600;
}

.client-group-desc {
  font-size: 12px;
  color: var(--n-text-color-3, rgb(118, 124, 130));
}

.update-status-line {
  padding: 0 18px 8px;
  font-size: 12px;
  color: var(--n-text-color-3, rgb(118, 124, 130));
  word-break: break-all;
}

.update-status-line.is-error {
  color: #d03050;
}

.setting-row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 11px 10px;
  border-radius: 9px;
  transition: background-color 0.15s ease;
}

.setting-row:hover {
  background: var(--n-color-embedded);
}

.setting-row + .setting-row {
  border-top: 1px solid var(--n-border-color);
}

.row-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.row-title {
  font-size: 13px;
  font-weight: 600;
}

.row-desc {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--n-text-color-3);
}

.row-control {
  display: flex;
  align-items: center;
  flex-shrink: 0;
}

.scan-engine-note {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 0 10px 8px;
  padding: 9px 12px;
  border: 1px solid var(--n-border-color);
  border-radius: 9px;
  background: var(--n-color-embedded);
  font-size: 11.5px;
  line-height: 1.6;
  color: var(--n-text-color-3);
}

.scan-engine-line {
  display: flex;
  gap: 8px;
}

.scan-engine-name {
  flex-shrink: 0;
  min-width: 72px;
  font-weight: 600;
  color: var(--n-text-color-2);
}

.seg-option {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
}

.seg-option .n-icon {
  font-size: 14px;
}

.time-offset-input {
  width: 150px;
}

.switch-wrap {
  display: inline-flex;
}

/* ── 外观 ── */
.panel-body {
  padding: 16px 20px 18px;
}

.appearance-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.block-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.block-title {
  font-size: 13px;
  font-weight: 650;
}

.block-desc {
  font-size: 12px;
  color: var(--n-text-color-3);
}

.block-reset {
  margin-left: auto;
}

.dirty-chip {
  padding: 0 7px;
  border-radius: 999px;
  font-size: 10.5px;
  line-height: 18px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 11%, transparent);
  white-space: nowrap;
}

.block-divider {
  height: 1px;
  background: var(--n-border-color);
}

.bg-body {
  display: flex;
  align-items: flex-start;
  gap: 24px;
}

.bg-left {
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex-shrink: 0;
  width: 250px;
}

.bg-preview-wrap {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  border: 1px solid var(--n-border-color);
  border-radius: 10px;
  overflow: hidden;
  background: var(--n-color-embedded);
  cursor: pointer;
}

.bg-preview {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 0.35s ease;
}

.bg-preview-wrap:hover .bg-preview {
  transform: scale(1.03);
}

.bg-empty {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 12px;
  color: var(--n-text-color-3);
}

.bg-status {
  position: absolute;
  top: 8px;
  right: 8px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 10.5px;
  color: #fff;
  background: rgba(0, 0, 0, 0.5);
  backdrop-filter: blur(6px);
}

.bg-status.is-new {
  background: var(--accent);
}

.bg-hover-hint {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  padding: 20px 10px 7px;
  font-size: 11px;
  color: #fff;
  text-align: center;
  background: linear-gradient(transparent, rgba(0, 0, 0, 0.55));
  opacity: 0;
  transition: opacity 0.2s ease;
  pointer-events: none;
}

.bg-preview-wrap:hover .bg-hover-hint {
  opacity: 1;
}

.bg-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.bg-right {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 4px;
}

.bg-right-empty {
  justify-content: center;
  min-height: 120px;
  font-size: 12px;
  color: var(--n-text-color-3);
}

.slider-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.slider-label {
  width: 64px;
  flex-shrink: 0;
  font-size: 12px;
  color: var(--n-text-color-3);
}

.slider-flex {
  flex: 1;
  min-width: 0;
}

.slider-val {
  width: 42px;
  flex-shrink: 0;
  text-align: right;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: var(--n-text-color-2);
}

.filter-select {
  width: 104px;
  flex-shrink: 0;
}

.block-note {
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--n-text-color-3);
}

.accent-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.accent-swatch {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  padding: 0;
  border: none;
  border-radius: 50%;
  cursor: pointer;
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.08);
  transition: transform 0.16s ease, box-shadow 0.16s ease;
}

.accent-swatch:hover {
  transform: translateY(-1px) scale(1.05);
}

.accent-swatch.active {
  box-shadow: 0 0 0 2px var(--n-color), 0 0 0 3.5px var(--swatch);
}

.accent-swatch .n-icon {
  font-size: 15px;
}

.accent-custom {
  position: relative;
  width: 26px;
  height: 26px;
  margin-left: 6px;
  border-radius: 50%;
  cursor: pointer;
  flex-shrink: 0;
  background: conic-gradient(from 210deg, #e04040, #f0a020, #18a058, #2080f0, #8b5cf6, #ec4899, #e04040);
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.08);
  transition: transform 0.16s ease, box-shadow 0.16s ease;
}

.accent-custom::after {
  content: '';
  position: absolute;
  inset: 7px;
  border-radius: 50%;
  background: var(--n-color);
  pointer-events: none;
}

.accent-custom:hover {
  transform: translateY(-1px) scale(1.05);
}

.accent-custom.active {
  box-shadow: 0 0 0 2px var(--n-color), 0 0 0 3.5px var(--accent);
}

.accent-custom input {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  padding: 0;
  border: none;
  opacity: 0;
  cursor: pointer;
}

.accent-hex {
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: var(--n-text-color-3);
}

/* ── 系统设置 ── */
.config-update {
  padding: 12px 20px 0 !important;
  margin: 0 !important;
  max-width: none !important;
}

.config-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 20px 4px;
}

.config-search {
  max-width: 340px;
}

.toolbar-meta {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  color: var(--n-text-color-3);
  white-space: nowrap;
}

.config-body {
  padding: 10px 20px 18px;
}

.category + .category {
  margin-top: 20px;
}

.category-head {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 0 2px 10px;
}

.category-icon {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  flex-shrink: 0;
  font-size: 16px;
  color: var(--cat);
  background: color-mix(in srgb, var(--cat) 11%, transparent);
}

.category-title {
  font-size: 14px;
  font-weight: 650;
}

.category-count {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
  white-space: nowrap;
}

.sub-collapse :deep(.n-collapse-item) {
  border: 1px solid var(--n-border-color);
  border-radius: 10px;
  background: var(--n-color);
  overflow: hidden;
  transition: border-color 0.16s ease;
}

.sub-collapse :deep(.n-collapse-item + .n-collapse-item) {
  margin-top: 7px;
}

.sub-collapse :deep(.n-collapse-item:hover) {
  border-color: color-mix(in srgb, var(--n-border-color) 55%, var(--accent) 25%);
}

.sub-collapse :deep(.n-collapse-item__header) {
  padding: 0 14px;
  min-height: 42px;
}

.sub-collapse :deep(.n-collapse-item__header-main) {
  width: 100%;
  min-width: 0;
}

.sub-collapse :deep(.n-collapse-item__content-wrapper .n-collapse-item__content-inner) {
  padding: 0 14px 6px;
}

.sub-header {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-width: 0;
}

.sub-heading {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.sub-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.sub-title {
  font-size: 13px;
  font-weight: 600;
}

.sub-count {
  min-width: 18px;
  padding: 0 6px;
  border-radius: 999px;
  font-size: 11px;
  line-height: 17px;
  text-align: center;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
}

.sub-desc {
  margin-left: auto;
  font-size: 12px;
  color: var(--n-text-color-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sub-fields {
  display: flex;
  flex-direction: column;
}

.field-block {
  display: grid;
  grid-template-columns: minmax(0, 1fr) var(--control-w);
  align-items: center;
  gap: 6px 28px;
  padding: 12px 2px;
  border-radius: 8px;
  transition: background-color 0.15s ease;
}

.field-block + .field-block {
  border-top: 1px solid var(--n-border-color);
}

.field-block.is-modified {
  background: color-mix(in srgb, var(--accent) 5%, transparent);
  box-shadow: inset 3px 0 0 var(--accent);
  border-radius: 4px 8px 8px 4px;
}

.field-block.is-stacked {
  grid-template-columns: minmax(0, 1fr);
  align-items: stretch;
}

.field-meta {
  min-width: 0;
}

.field-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.field-label {
  font-size: 13px;
  font-weight: 600;
}

.modified-badge {
  padding: 0 6px;
  border-radius: 999px;
  font-size: 10px;
  line-height: 16px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent) 11%, transparent);
  white-space: nowrap;
}

.field-desc {
  margin-top: 3px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--n-text-color-3);
}

.field-foot {
  margin-top: 5px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.field-key {
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10.5px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
}

.field-hint {
  font-size: 11px;
  color: var(--n-text-color-3);
}

.field-control {
  display: flex;
  justify-content: flex-end;
  min-width: 0;
}

.field-control :deep(.n-input),
.field-control :deep(.n-input-number),
.field-control :deep(.n-select) {
  width: 100%;
}

.field-control :deep(.n-switch) {
  flex-shrink: 0;
}

.field-block.is-stacked .field-control {
  justify-content: flex-start;
}

.list-editor {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.list-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 44px 0 34px;
  font-size: 13px;
  color: var(--n-text-color-3);
}

.empty-state p {
  margin: 0;
}

/* ── 重启提示 ── */
.restart-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 16px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid color-mix(in srgb, #f0a020 25%, var(--n-border-color));
  background: color-mix(in srgb, #f0a020 6%, transparent);
}

.restart-info {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.restart-icon {
  display: flex;
  font-size: 18px;
  color: #f0a020;
}

.restart-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.restart-title {
  font-size: 12.5px;
  font-weight: 600;
}

.restart-desc {
  font-size: 11.5px;
  color: var(--n-text-color-3);
}

.restart-hint {
  margin-top: 8px;
  font-size: 12px;
  color: var(--n-text-color-3);
}

/* ── 悬浮保存条 ── */
.save-bar {
  position: sticky;
  bottom: 16px;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 16px;
  padding: 10px 12px 10px 18px;
  border: 1px solid color-mix(in srgb, var(--accent) 28%, var(--n-border-color));
  border-radius: 14px;
  background: color-mix(in srgb, var(--n-color) 86%, transparent);
  backdrop-filter: blur(14px) saturate(1.25);
  box-shadow: 0 14px 36px -14px rgba(16, 24, 40, 0.4);
}

.save-info {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}

.save-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--accent) 15%, transparent);
}

.save-link {
  padding: 0;
  border: none;
  background: none;
  font-size: 12px;
  color: var(--accent);
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
}

.save-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.save-bar-fade-enter-active,
.save-bar-fade-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.save-bar-fade-enter-from,
.save-bar-fade-leave-to {
  opacity: 0;
  transform: translateY(8px);
}

/* ── 保存确认弹窗 ── */
.modal-sub {
  margin: 0 0 14px;
  font-size: 12px;
  color: var(--n-text-color-3);
}

.diff-list {
  max-height: 46vh;
  overflow: auto;
  display: flex;
  flex-direction: column;
}

.diff-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 2px;
}

.diff-row + .diff-row {
  border-top: 1px solid var(--n-border-color);
}

.diff-label {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  font-weight: 600;
}

.diff-label code {
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 10.5px;
  font-weight: 400;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: var(--n-text-color-3);
  background: var(--n-color-embedded);
}

.diff-values {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.diff-values .n-icon {
  color: var(--n-text-color-3);
  flex-shrink: 0;
}

.old-val {
  color: var(--n-text-color-3);
  text-decoration: line-through;
  word-break: break-all;
}

.new-val {
  color: var(--accent);
  font-weight: 600;
  word-break: break-all;
}

.modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* ── 响应式 ── */
@media (max-width: 760px) {
  .page-head {
    align-items: flex-start;
  }

  .page-title {
    font-size: 22px;
  }

  .bg-body {
    flex-direction: column;
    gap: 16px;
  }

  .bg-left {
    width: 100%;
    max-width: 360px;
  }

  .bg-right-empty {
    min-height: 0;
  }

  .field-block {
    grid-template-columns: minmax(0, 1fr);
    align-items: stretch;
    gap: 8px;
  }

  .field-control {
    justify-content: flex-start;
  }

  .sub-desc {
    display: none;
  }
}

@media (max-width: 640px) {
  .setting-page {
    margin: 14px auto 32px;
    padding: 0 10px;
  }

  .page-head {
    flex-direction: row;
    align-items: flex-start;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 10px;
    padding-bottom: 12px;
  }

  .page-head-text {
    flex: 1 1 auto;
    min-width: 0;
  }

  .page-title {
    font-size: 21px;
  }

  .page-subtitle {
    display: none;
  }

  .env-pill {
    flex: none;
  }

  .panel-head {
    flex-wrap: wrap;
    padding: 13px 14px;
  }

  .panel-actions {
    width: 100%;
    justify-content: flex-start;
  }

  .panel-body {
    padding: 14px;
  }

  .row-list {
    padding: 4px 6px;
  }

  .setting-row {
    flex-wrap: wrap;
    gap: 10px;
    padding: 10px 8px;
  }

  .row-text {
    flex: 1 1 190px;
    min-width: 0;
  }

  .row-control {
    width: auto;
    margin-left: auto;
    justify-content: flex-end;
  }

  .client-collapse :deep(.n-collapse-item__header) {
    padding: 11px 12px;
  }

  .client-collapse :deep(.n-collapse-item__content-inner) {
    padding: 0 2px 6px;
  }

  .client-group-head {
    gap: 6px;
  }

  .update-status-line {
    padding: 0 12px 8px;
  }

  .scan-engine-note {
    margin: 0 6px 8px;
  }

  .scan-engine-line {
    flex-direction: column;
    gap: 1px;
  }

  .scan-engine-name {
    min-width: 0;
  }

  .config-update {
    padding: 10px 14px 0 !important;
  }

  .config-toolbar {
    flex-wrap: wrap;
    padding: 12px 14px 2px;
  }

  .config-search {
    max-width: none;
    width: 100%;
  }

  .toolbar-meta {
    margin-left: 0;
    width: 100%;
    justify-content: space-between;
  }

  .config-body {
    padding: 8px 14px 14px;
  }

  .restart-strip {
    flex-direction: column;
    align-items: flex-start;
  }

  .save-bar {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
    padding: 12px 14px;
    bottom: 10px;
  }

  .save-actions {
    justify-content: flex-end;
  }

  .time-offset-input {
    width: 100% !important;
  }

  .row-control :deep(.n-input-number) {
    width: 100%;
  }
}

@media (prefers-reduced-motion: reduce) {
  .panel {
    animation: none;
  }

  .bg-preview,
  .accent-swatch,
  .setting-row,
  .field-block,
  .save-bar-fade-enter-active,
  .save-bar-fade-leave-active {
    transition: none;
  }
}
</style>
