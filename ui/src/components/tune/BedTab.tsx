import { usePrinter } from '../../state/printer'
import { MeshCard, ProfilesCard } from './BedMesh'
import { BedSoakCard } from './BedSoakCard'
import { LevelingCard, useLeveling } from './LevelingCard'
import { MESH_CARD_ID } from './mesh'
import { TuneCamera } from './TuneCamera'

/** Whether the printer has anything for the Bed tab: a bed mesh, the bed soak test, or leveling. */
export function useHasBed() {
  const mesh = usePrinter((s) => 'bed_mesh' in s.status)
  const soak = usePrinter((s) => 'vo_bed_soak' in s.status)
  const leveling = useLeveling().any
  return mesh || soak || leveling
}

/** Tune's Bed tab: the mesh with its profiles, leveling, and the bed soak test with its past runs. */
export function BedTab() {
  const mesh = usePrinter((s) => 'bed_mesh' in s.status)
  const soak = usePrinter((s) => 'vo_bed_soak' in s.status)
  const leveling = useLeveling().any
  // Narrow, the cards stack as mesh, profiles, leveling, soak. Wide, the soak goes under the mesh and the profiles
  // and leveling make a column beside both.
  const side = mesh || leveling
  const wide = side && (mesh || soak)
  return (
    <div className={`grid items-start gap-3.5 ${wide ? 'xl:grid-cols-[minmax(0,1fr)_380px]' : ''}`}>
      {mesh && (
        <div id={MESH_CARD_ID} className="min-w-0 scroll-mt-4 xl:col-start-1 xl:row-start-1">
          <MeshCard />
        </div>
      )}
      {side && (
        <div className={`grid content-start items-start gap-3.5 lg:grid-cols-2 ${wide ? 'xl:col-start-2 xl:row-span-2 xl:row-start-1 xl:grid-cols-1' : ''}`}>
          <TuneCamera card />
          {mesh && <ProfilesCard />}
          {leveling && <LevelingCard />}
        </div>
      )}
      {soak && (
        <div className={`min-w-0 xl:col-start-1 ${mesh ? 'xl:row-start-2' : 'xl:row-start-1'}`}>
          <BedSoakCard />
        </div>
      )}
    </div>
  )
}
