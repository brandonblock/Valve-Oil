// Settings → Updates with a USB drive holding Valve Oil in the printer (OpenSpec change vo-screen-usb-install): a card
// between the automatic-update rows and Uninstall with the drive's release against the installed one, and Install from
// USB drive while the status service would start it. When it wouldn't, the button is hidden and the reason shows in its
// place. Tapping it asks once, then shows the start until the USB installer takes the screen.
import type { ReactNode } from 'react'
import { CircleX, HardDrive, LoaderCircle, RefreshCw } from 'lucide-react'
import { SettingsFrame } from './system'

function Toggle({ on }: { on: boolean }) {
  return (
    <span className={`relative inline-block h-[32px] w-[56px] rounded-full ${on ? 'bg-accent' : 'bg-inset'}`}>
      <span className={`absolute top-[3px] h-[26px] w-[26px] rounded-full bg-page ${on ? 'left-[27px]' : 'left-[3px]'}`} />
    </span>
  )
}

function Row({ name, sub, children, first }: { name: string; sub?: string; children: ReactNode; first?: boolean }) {
  return (
    <div className={`flex min-h-[60px] items-center gap-3 px-4 py-1.5 ${first ? '' : 'border-t border-line'}`}>
      <div className="min-w-0 flex-1">
        <div className="text-[16px] font-semibold">{name}</div>
        {sub && <div className="text-[13px] text-ink-3">{sub}</div>}
      </div>
      {children}
    </div>
  )
}

type Drive = 'newer' | 'same' | 'older' | 'mixed' | 'busy' | 'checking'

const DRIVES: Record<Drive, { release: string; tag?: string; tagClass?: string; reason?: string }> = {
  newer: { release: '26.12.11.1', tag: 'Newer', tagClass: 'text-accent-ink' },
  same: { release: '26.12.10.1', tag: 'Installed', tagClass: 'text-ink-3' },
  older: { release: '26.12.03.2', reason: 'Older than the installed 26.12.10.1' },
  mixed: { release: '26.12.11.1', reason: 'This drive mixes Valve Oil releases. Empty its QD_Update folder and extract the download again.' },
  busy: { release: '26.12.11.1', tag: 'Newer', tagClass: 'text-accent-ink', reason: 'A print is running' },
  checking: { release: '26.12.11.1', tag: 'Newer', tagClass: 'text-accent-ink' },
}

function UsbCard({ drive }: { drive: Drive }) {
  const d = DRIVES[drive]
  return (
    <div className="card flex items-center gap-4 px-4! py-3!">
      <HardDrive size={22} className="flex-none text-ink-2" />
      <div className="min-w-0 flex-1">
        <div className="section-label">USB drive</div>
        <div className="flex items-baseline gap-2">
          <span className="num text-[19px] font-bold">{d.release}</span>
          {d.tag && <span className={`text-[14px] font-semibold ${d.tagClass}`}>{d.tag}</span>}
        </div>
        {d.reason && <div className={`text-[13px] ${drive === 'mixed' || drive === 'older' ? 'text-warn' : 'text-ink-3'}`}>{d.reason}</div>}
      </div>
      {drive === 'checking' && <span className="flex items-center gap-2 text-[14px] text-ink-2"><LoaderCircle size={18} /> Checking the drive…</span>}
      {(drive === 'newer' || drive === 'same') && (
        <button className={`btn ${drive === 'newer' ? 'btn-primary' : ''} h-[52px] px-4! text-[15px]!`}>Install from USB drive</button>
      )}
    </div>
  )
}

function Updates({ drive, overlay }: { drive: Drive; overlay?: ReactNode }) {
  return (
    <SettingsFrame pane="updates">
      <div className="card flex items-center gap-4 p-4!">
        <div className="min-w-0 flex-1">
          <div className="section-label">Valve Oil</div>
          <div className="num text-[22px] font-bold">26.12.10.1</div>
          <div className="text-[14px] text-good">Up to date · checked 10 minutes ago</div>
        </div>
        <button className="btn h-[52px] px-4! text-[15px]!"><RefreshCw size={18} /> Check now</button>
      </div>
      <div className="card p-0!">
        <Row first name="Automatic updates" sub="Between 02:00 and 06:00"><Toggle on /></Row>
        <Row name="Experimental updates"><Toggle on={false} /></Row>
      </div>
      <UsbCard drive={drive} />
      <button className="btn btn-danger mt-auto h-[52px] text-[15px]!">Uninstall Valve Oil</button>
      {overlay}
    </SettingsFrame>
  )
}

function Sheet({ children }: { children: ReactNode }) {
  return <div className="absolute inset-0 grid place-items-center bg-[rgb(0_0_0/0.6)]">{children}</div>
}

function Confirm() {
  return (
    <Sheet>
      <div className="card flex w-[460px] flex-col gap-3 p-5!">
        <div className="text-[20px] font-bold">Open the USB installer?</div>
        <div className="text-[15px] text-ink-2">Valve Oil 26.12.11.1 from the drive. Nothing changes until you tap Install.</div>
        <div className="mt-2 grid grid-cols-2 gap-3">
          <button className="btn h-[56px] text-[16px]!">Back</button>
          <button className="btn btn-primary h-[56px] text-[16px]!"><HardDrive size={20} /> Open installer</button>
        </div>
      </div>
    </Sheet>
  )
}

function Starting() {
  return (
    <Sheet>
      <div className="card flex w-[460px] flex-col items-center gap-3 p-6! text-center">
        <LoaderCircle size={36} className="text-accent-ink" />
        <div className="text-[20px] font-bold">Starting the USB installer</div>
        <div className="text-[15px] text-ink-2">Copying Valve Oil 26.12.11.1 from the drive…</div>
      </div>
    </Sheet>
  )
}

function Failed() {
  return (
    <Sheet>
      <div className="card flex w-[460px] flex-col gap-3 p-5!">
        <div className="flex items-center gap-2 text-[20px] font-bold"><CircleX size={22} className="text-bad" /> The USB installer didn't start</div>
        <div className="text-[15px] text-ink-2">This drive mixes Valve Oil releases. Empty its QD_Update folder and extract the USB download to the drive again.</div>
        <button className="btn mt-2 h-[56px] text-[16px]!">Close</button>
      </div>
    </Sheet>
  )
}

export const USB_INSTALL: Record<string, () => ReactNode> = {
  'usb-newer': () => <Updates drive="newer" />,
  'usb-same': () => <Updates drive="same" />,
  'usb-older': () => <Updates drive="older" />,
  'usb-mixed': () => <Updates drive="mixed" />,
  'usb-busy': () => <Updates drive="busy" />,
  'usb-checking': () => <Updates drive="checking" />,
  'usb-confirm': () => <Updates drive="newer" overlay={<Confirm />} />,
  'usb-starting': () => <Updates drive="newer" overlay={<Starting />} />,
  'usb-failed': () => <Updates drive="newer" overlay={<Failed />} />,
}
